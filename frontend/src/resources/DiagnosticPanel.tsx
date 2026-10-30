import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { DateText, ErrorNote, Field, Modal } from "../components/ui";
import type { Conversation, ConversationDetail } from "../conversations/types";
import type { DiagnosticCase, RepairPlan } from "./types";

export function DiagnosticPanel({
  conversationId,
}: {
  conversationId: string;
}) {
  const cases = useQuery<DiagnosticCase[]>(
    "/diagnostic-cases?source_conversation_id=" + conversationId,
    3000,
  );
  const plans = useQuery<RepairPlan[]>(
    "/repair-plans?source_conversation_id=" + conversationId,
    3000,
  );
  const [error, setError] = useState<string>();
  return (
    <>
      <ErrorNote message={error} />
      {cases.data?.length ? (
        <details className="advanced">
          <summary>
            任务关联 · {cases.data.filter((c) => c.active).length} 个有效范围
          </summary>
          {cases.data.map((c) => (
            <div className="memory-entry" key={c.id}>
              <strong>
                {c.task_code} {c.target_title}
              </strong>
              <p className="muted">
                {c.active
                  ? c.actions.length
                    ? "可执行指定操作"
                    : "只读"
                  : "已失效"}{" "}
                · {c.used_reads}/{c.max_reads} 次读取 ·{" "}
                <DateText value={c.expires_at} />
              </p>
              {c.active && (
                <button
                  className="button secondary"
                  onClick={async () => {
                    try {
                      await post("/diagnostic-cases/" + c.id + "/revoke", {
                        expected_revision: c.revision,
                      });
                      cases.refresh();
                    } catch (e) {
                      setError(e instanceof Error ? e.message : "撤销失败");
                    }
                  }}
                >
                  撤销授权
                </button>
              )}
            </div>
          ))}
        </details>
      ) : null}
      {plans.data?.map((p) => (
        <div className="memory-entry" key={p.id}>
          <strong>
            修复提案 · {p.action}
            {p.step_key ? " / " + p.step_key : ""}
          </strong>
          <p>{p.reason}</p>
          <p className="muted">
            {p.status} · 目标版本 {p.target_hash.slice(0, 10)}
          </p>
          {p.status === "proposed" && (
            <div className="modal-actions">
              {(["reject", "approve"] as const).map((decision) => (
                <button
                  key={decision}
                  className="button secondary"
                  onClick={async () => {
                    try {
                      await post("/repair-plans/" + p.id + "/decision", {
                        expected_revision: p.revision,
                        decision,
                      });
                      plans.refresh();
                    } catch (e) {
                      setError(e instanceof Error ? e.message : "操作失败");
                    }
                  }}
                >
                  {decision === "approve" ? "执行此操作" : "拒绝"}
                </button>
              ))}
            </div>
          )}
          {Object.keys(p.result).length > 0 && (
            <pre className="json-view">{JSON.stringify(p.result, null, 2)}</pre>
          )}
        </div>
      ))}
    </>
  );
}

export function AssociateTaskDialog({
  conversation,
  onClose,
  onSelected,
}: {
  conversation: ConversationDetail;
  onClose: () => void;
  onSelected: (c: DiagnosticCase) => void;
}) {
  const spaces = useQuery<Conversation[]>("/conversations?kind=workspace");
  const [filter, setFilter] = useState("");
  const [target, setTarget] = useState("");
  const detail = useQuery<ConversationDetail>(
    target ? "/conversations/" + target : null,
  );
  const [runId, setRunId] = useState("");
  const [categories, setCategories] = useState([
    "summary",
    "events",
    "technical",
  ]);
  const [actions, setActions] = useState<string[]>([]);
  const [egress, setEgress] = useState(false);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const c = await post<DiagnosticCase>("/diagnostic-cases", {
        source_conversation_id: conversation.id,
        agent_id: conversation.members[0]?.agent_id,
        target_conversation_id: target,
        target_run_id: runId || null,
        categories,
        actions,
        allow_egress: egress,
      });
      onSelected(c);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "关联失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="关联任务" onClose={onClose}>
      <Field label="搜索任务">
        <input
          autoFocus
          placeholder="任务名称或 MAC 编号"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
      </Field>
      <Field label="目标任务">
        <select
          required
          value={target}
          onChange={(e) => {
            setTarget(e.target.value);
            setRunId("");
          }}
        >
          <option value="">请选择</option>
          {spaces.data
            ?.filter((c) =>
              (c.title + c.task_code)
                .toLowerCase()
                .includes(filter.toLowerCase()),
            )
            .map((c) => (
              <option key={c.id} value={c.id}>
                {c.task_code} {c.title}
              </option>
            ))}
        </select>
      </Field>
      <Field label="运行">
        <select value={runId} onChange={(e) => setRunId(e.target.value)}>
          <option value="">关联时固定最近一次运行</option>
          {detail.data?.executions
            .filter((e) => e.run_id)
            .map((e) => (
              <option key={e.id} value={e.run_id!}>
                {e.status} · {new Date(e.created_at * 1000).toLocaleString()}
              </option>
            ))}
        </select>
      </Field>
      <Field label="可读取内容">
        <div className="recipient-pills">
          {Object.entries({
            summary: "进度",
            events: "调度事件",
            technical: "技术日志",
            content: "任务正文",
            inputs: "实际输入",
            configuration: "配置元数据",
          }).map(([id, label]) => (
            <label key={id}>
              <input
                type="checkbox"
                checked={categories.includes(id)}
                onChange={(e) =>
                  setCategories(
                    e.target.checked
                      ? [...categories, id]
                      : categories.filter((c) => c !== id),
                  )
                }
              />
              {label}
            </label>
          ))}
        </div>
      </Field>
      <details className="advanced">
        <summary>操作与对外发送（可选）</summary>
        <p className="muted">
          以下动作在本次范围内预授权；未选中的修复提案需单独审查。
        </p>
        {Object.entries({
          pause: "暂停",
          resume: "恢复",
          retry: "重试指定失败节点",
        }).map(([id, label]) => (
          <label className="check-row" key={id}>
            <input
              type="checkbox"
              checked={actions.includes(id)}
              onChange={(e) =>
                setActions(
                  e.target.checked
                    ? [...actions, id]
                    : actions.filter((a) => a !== id),
                )
              }
            />
            {label}
          </label>
        ))}
        <label className="check-row">
          <input
            type="checkbox"
            checked={egress}
            onChange={(e) => setEgress(e.target.checked)}
          />
          允许将获准资料用于外部查询（还需任务联网设置允许）
        </label>
      </details>
      <p className="muted">
        本次授权 1 小时有效，最多读取 30 次。关联本身不会启动目标任务。
      </p>
      <ErrorNote message={error || spaces.error || detail.error} />
      <div className="modal-actions">
        <button
          className="button primary"
          disabled={busy || !target || !categories.length}
          onClick={() => void create()}
        >
          关联
        </button>
      </div>
    </Modal>
  );
}
