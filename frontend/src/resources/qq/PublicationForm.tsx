import { useState } from "react";
import { post } from "../../api";
import { ErrorNote, Field, Modal } from "../../components/ui";
import { useQuery } from "../../hooks";
import {
  labels,
  type Run,
  type RunSummary,
  type Workflow,
} from "../../projects/workflows/types";
import type { Bot, Destination, Publication } from "./types";
import { isTargetBound } from "./types";

const publicationStatuses: Record<string, string> = {
  pending: "等待发送",
  queued: "等待发送",
  sending: "发送中",
  sent: "已发送",
  delivered: "已发送",
  failed: "发送失败",
  unknown: "发送结果未确认",
  expired: "发送已过期",
};

export function PublicationForm({
  item,
  bots,
  onClose,
}: {
  item: Destination;
  bots: Bot[];
  onClose: () => void;
}) {
  const [appId, setAppId] = useState("");
  const [workflowId, setWorkflowId] = useState("");
  const [runId, setRunId] = useState("");
  const [nodeKey, setNodeKey] = useState("");
  const [text, setText] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [receipt, setReceipt] = useState<string>();
  const path = `/qq/destinations/${item.id}/publications`;
  const history = useQuery<{ items: Publication[] }>(path, 5000);
  const workflows = useQuery<Workflow[]>(
    item.project_id ? `/projects/${item.project_id}/workflows` : null,
  );
  const runs = useQuery<RunSummary[]>(
    workflowId ? `/project-workflows/${workflowId}/runs` : null,
  );
  const run = useQuery<Run>(runId ? `/project-workflow-runs/${runId}` : null);
  const allowed = bots.filter(
    (bot) =>
      bot.enabled &&
      bot.has_secret &&
      item.targets.some(
        (target) =>
          target.app_id === bot.app_id &&
          isTargetBound(target) &&
          target.allow_publish,
      ),
  );
  const bot = allowed.find((entry) => entry.app_id === appId);
  const results =
    run.data?.nodes.filter(
      (node) =>
        node.output &&
        node.status === "succeeded" &&
        (bot?.mode !== "agent" ||
          node.agent_version_id === bot.agent_version_id),
    ) ?? [];
  const canPublish =
    !!bot &&
    confirmed &&
    !!text.trim() &&
    results.some((node) => node.key === nodeKey);

  async function publish() {
    if (!canPublish) return;
    setBusy(true);
    setError(undefined);
    setReceipt(undefined);
    try {
      const result = await post<{ id: string; status: string }>(path, {
        app_id: appId,
        run_id: runId,
        node_key: nodeKey,
        text: text.trim(),
      });
      setReceipt(publicationStatuses[result.status] ?? "已登记发布");
      setConfirmed(false);
      setText("");
      history.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "发布失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="发布 QQ 公开摘要" onClose={() => !busy && onClose()} wide>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void publish();
        }}
      >
        <p>
          目标 QQ 群为 <strong>{item.label}</strong>
          。机器人会发送下方审核通过的文字。
        </p>
        <Field label="发布机器人">
          <select
            required
            value={appId}
            onChange={(event) => {
              setAppId(event.target.value);
              setNodeKey("");
              setConfirmed(false);
            }}
          >
            <option value="">选择已获发布授权的机器人</option>
            {allowed.map((entry) => (
              <option key={entry.app_id} value={entry.app_id}>
                {entry.label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="来源流程">
          <select
            required
            value={workflowId}
            onChange={(event) => {
              setWorkflowId(event.target.value);
              setRunId("");
              setNodeKey("");
              setConfirmed(false);
            }}
          >
            <option value="">选择流程</option>
            {workflows.data?.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.title}
              </option>
            ))}
          </select>
        </Field>
        <Field label="来源运行">
          <select
            required
            value={runId}
            onChange={(event) => {
              setRunId(event.target.value);
              setNodeKey("");
              setConfirmed(false);
            }}
          >
            <option value="">选择运行记录</option>
            {runs.data?.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {new Date(entry.created_at * 1000).toLocaleString()} ·{" "}
                {labels[entry.status] ?? entry.status}
              </option>
            ))}
          </select>
        </Field>
        <Field label="来源成果">
          <select
            required
            value={nodeKey}
            onChange={(event) => {
              setNodeKey(event.target.value);
              setConfirmed(false);
            }}
          >
            <option value="">选择已交付成果</option>
            {results.map((node) => (
              <option key={node.key} value={node.key}>
                {node.title} · v{node.output?.version}
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="对外公开文字"
          help="群内成员可见。请填写面向群成员的摘要，并审核涉及个人信息、附件内容和任务细节的段落。"
        >
          <textarea
            required
            maxLength={1000}
            value={text}
            rows={4}
            onChange={(event) => {
              setText(event.target.value);
              setConfirmed(false);
            }}
          />
        </Field>
        <label className="check-row">
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          我已核对目标群及公开文字，确认发送
        </label>
        <ErrorNote
          message={error || workflows.error || runs.error || run.error}
        />
        {receipt && (
          <p className="notice" role="status">
            {receipt}
          </p>
        )}
        <div className="modal-actions">
          <button
            type="submit"
            className="button primary"
            disabled={busy || !canPublish}
          >
            发送公开摘要
          </button>
        </div>
      </form>
      <div className="qq-publication-history">
        <h4>发布记录</h4>
        <ErrorNote message={history.error} />
        {!history.loading && !history.error && !history.data?.items.length && (
          <p className="muted">还没有发布记录。</p>
        )}
        {history.data?.items.map((entry) => (
          <details key={entry.id}>
            <summary>
              {publicationStatuses[entry.status] ?? entry.status} ·{" "}
              {bots.find((target) => target.app_id === entry.app_id)?.label ??
                entry.app_id}
            </summary>
            <p className="qq-publication-text">{entry.text}</p>
          </details>
        ))}
      </div>
    </Modal>
  );
}
