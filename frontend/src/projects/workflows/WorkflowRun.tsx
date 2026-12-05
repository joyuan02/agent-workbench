import { useRef, useState } from "react";
import { post } from "../../api";
import { ErrorNote, Markdown, Modal } from "../../components/ui";
import type { DeliveryVersion } from "../../conversations/deliveryTypes";
import { useQuery } from "../../hooks";
import { labels, type Run, type RunNode } from "./types";
import { WorkflowUsage } from "./WorkflowUsage";
import { WorkflowChangePlan } from "./WorkflowChangePlan";

const commandNames: Record<string, string> = {
  retry_failed_node: "重试步骤",
  recheck_blocked_node: "重新检查",
  continue_node: "继续执行",
};

function Review({
  node,
  run,
  onDone,
}: {
  node: RunNode;
  run: Run;
  onDone: () => void;
}) {
  const target = node.inputs.find(
    (input) => input.input_key === node.review_input_key,
  );
  const artifact = useQuery<DeliveryVersion>(
    target?.artifact_id ? `/artifacts/${target.artifact_id}` : null,
  );
  const [action, setAction] = useState("approve");
  const [note, setNote] = useState("");
  const [targetNode, setTargetNode] = useState(target?.node_key || "");
  const [risks, setRisks] = useState<{ key: string; reason: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const operation = useRef<{ payload: string; key: string } | undefined>(
    undefined,
  );

  async function submit() {
    if (!artifact.data || !target?.artifact_id) return;
    const body = {
      expected_revision: node.revision,
      artifact_id: target.artifact_id,
      expected_hash: target.content_hash,
      action,
      note,
      target_node_key: action === "request_changes" ? targetNode : null,
      unresolved_items: action === "accept_with_conditions" ? risks : [],
    };
    const payload = JSON.stringify(body);
    if (operation.current?.payload !== payload)
      operation.current = { payload, key: crypto.randomUUID() };
    setBusy(true);
    setError("");
    try {
      await post(
        `/project-workflow-runs/${run.id}/nodes/${node.key}/decision`,
        body,
        { "Idempotency-Key": operation.current.key },
      );
      onDone();
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    } finally {
      setBusy(false);
    }
  }

  const work = artifact.data?.validation?.work_assurance as
    | {
        blocking_questions?: string[];
        questions?: { key: string; question: string; status: string }[];
      }
    | undefined;
  return (
    <div className="workflow-stack">
      <ErrorNote message={artifact.error || error} />
      {artifact.data && (
        <>
          <strong>待确认成果 · v{artifact.data.version}</strong>
          <div className="workflow-result-preview">
            <Markdown content={artifact.data.content} />
          </div>
          {!!work?.questions?.length && (
            <details>
              <summary>工作检查与质疑</summary>
              {work.questions.map((question) => (
                <div key={question.key}>
                  {question.key} · {question.question} · {question.status}
                </div>
              ))}
            </details>
          )}
        </>
      )}
      <label>
        决定
        <select
          value={action}
          onChange={(event) => setAction(event.target.value)}
        >
          <option value="approve">通过</option>
          <option value="accept_with_conditions">带条件采纳</option>
          <option value="request_changes">退回修订</option>
        </select>
      </label>
      <label>
        {action === "request_changes" ? "修改意见" : "确认备注"}
        <textarea
          value={note}
          onChange={(event) => setNote(event.target.value)}
          maxLength={4000}
          rows={3}
        />
      </label>
      {action === "request_changes" && (
        <label>
          退回步骤
          <select
            value={targetNode}
            onChange={(event) => setTargetNode(event.target.value)}
          >
            <option value="">选择步骤</option>
            {run.nodes
              .filter((entry) => entry.kind === "agent")
              .map((entry) => (
                <option key={entry.key} value={entry.key}>
                  {entry.title}
                </option>
              ))}
          </select>
        </label>
      )}
      {action === "accept_with_conditions" && (
        <fieldset>
          <legend>未决事项与后续处理</legend>
          {risks.map((risk, index) => (
            <div className="workflow-actions" key={index}>
              <input
                aria-label="事项编号"
                value={risk.key}
                onChange={(event) =>
                  setRisks(
                    risks.map((entry, i) =>
                      i === index
                        ? { ...entry, key: event.target.value }
                        : entry,
                    ),
                  )
                }
              />
              <input
                aria-label="理由与后续处理"
                value={risk.reason}
                onChange={(event) =>
                  setRisks(
                    risks.map((entry, i) =>
                      i === index
                        ? { ...entry, reason: event.target.value }
                        : entry,
                    ),
                  )
                }
              />
              <button
                className="button"
                onClick={() => setRisks(risks.filter((_, i) => i !== index))}
              >
                移除
              </button>
            </div>
          ))}
          <button
            className="button"
            onClick={() =>
              setRisks([
                ...risks,
                {
                  key:
                    work?.blocking_questions?.find(
                      (key) => !risks.some((risk) => risk.key === key),
                    ) || "",
                  reason: "",
                },
              ])
            }
          >
            添加未决事项
          </button>
        </fieldset>
      )}
      <button
        className="button primary"
        disabled={busy || !artifact.data}
        onClick={() => void submit()}
      >
        提交决定
      </button>
    </div>
  );
}

function HumanInput({
  node,
  run,
  onDone,
}: {
  node: RunNode;
  run: Run;
  onDone: () => void;
}) {
  const [values, setValues] = useState<
    Record<string, string | number | boolean | null>
  >({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const operation = useRef<{ payload: string; key: string } | undefined>(
    undefined,
  );
  async function submit() {
    setBusy(true);
    setError("");
    const body = { expected_revision: node.revision, values };
    const payload = JSON.stringify(body);
    if (operation.current?.payload !== payload)
      operation.current = { payload, key: crypto.randomUUID() };
    try {
      await post(
        `/project-workflow-runs/${run.id}/nodes/${node.key}/submit`,
        body,
        { "Idempotency-Key": operation.current.key },
      );
      onDone();
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="workflow-stack"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {node.fields.map((field) => (
        <label key={field.key}>
          {field.label}
          {field.type === "boolean" ? (
            <select
              value={String(values[field.key] ?? "")}
              required={field.required}
              onChange={(event) =>
                setValues({
                  ...values,
                  [field.key]: event.target.value
                    ? event.target.value === "true"
                    : null,
                })
              }
            >
              <option value="">请选择</option>
              <option value="true">是</option>
              <option value="false">否</option>
            </select>
          ) : (
            <input
              required={field.required}
              type={field.type}
              min={field.min ?? undefined}
              max={field.max ?? undefined}
              step={field.type === "number" ? "any" : undefined}
              maxLength={field.max_length}
              value={String(values[field.key] ?? "")}
              onChange={(event) =>
                setValues({
                  ...values,
                  [field.key]:
                    field.type === "number"
                      ? event.target.value === ""
                        ? null
                        : Number(event.target.value)
                      : event.target.value,
                })
              }
            />
          )}
        </label>
      ))}
      <ErrorNote message={error} />
      <button className="button primary" disabled={busy} type="submit">
        提交输入
      </button>
    </form>
  );
}

function ArtifactPreview({
  identity,
  close,
}: {
  identity: string;
  close: () => void;
}) {
  const query = useQuery<DeliveryVersion>(`/artifacts/${identity}`);
  return (
    <Modal
      title={`成果${query.data ? ` · v${query.data.version}` : ""}`}
      onClose={close}
      wide
    >
      <ErrorNote message={query.error} />
      {query.data && <Markdown content={query.data.content} />}
    </Modal>
  );
}

export function WorkflowRun({
  id,
  openTask,
  onChange,
  onRevise,
  onOpenRun,
}: {
  id: string;
  openTask: (id: string) => void;
  onChange: () => void;
  onRevise: (run: string) => void;
  onOpenRun: (id: string) => void;
}) {
  const query = useQuery<Run>(`/project-workflow-runs/${id}`, 1200);
  const [artifactId, setArtifactId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const operation = useRef<{ payload: string; key: string } | undefined>(
    undefined,
  );
  const run = query.data;
  function refresh() {
    query.refresh();
    onChange();
  }
  async function command(action: string, node?: RunNode) {
    if (!run) return;
    setBusy(true);
    setError("");
    const body = {
      expected_revision: node?.revision ?? run.revision,
      action,
      node_key: node?.key ?? null,
    };
    const payload = JSON.stringify(body);
    if (operation.current?.payload !== payload)
      operation.current = { payload, key: crypto.randomUUID() };
    try {
      await post(`/project-workflow-runs/${run.id}/commands`, body, {
        "Idempotency-Key": operation.current.key,
      });
      refresh();
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    } finally {
      setBusy(false);
    }
  }
  if (!run) return <ErrorNote message={query.error} />;
  return (
    <section className="workflow-stack" aria-label="工作流运行">
      <header className="workflow-actions">
        <h3>{labels[run.status] || run.status}</h3>
        {!run.finished_at && run.status !== "cancelling" && (
          <button
            className="button"
            disabled={busy}
            onClick={() => void command("cancel")}
          >
            取消本轮
          </button>
        )}
        {run.status === "changes_requested" && (
          <button className="button primary" onClick={() => onRevise(run.id)}>
            发起修订批次
          </button>
        )}
      </header>
      <ErrorNote message={query.error || error} />
      <WorkflowUsage key={run.id} run={run} onArtifact={setArtifactId} />
      {run.change_plan && (
        <details className="workflow-card">
          <summary>查看启动时的变更影响</summary>
          <WorkflowChangePlan
            plan={run.change_plan}
            titles={new Map(run.nodes.map((node) => [node.key, node.title]))}
          />
        </details>
      )}
      {run.nodes.map((node) => (
        <article className="workflow-card workflow-stack" key={node.key}>
          <div className="workflow-actions">
            <strong>{node.title}</strong>
            <span className={`workflow-status status-${node.status}`}>
              {node.reused_from
                ? "沿用既有成果"
                : labels[node.status] || node.status}
            </span>
            <button
              className="button"
              onClick={() => openTask(node.conversation_id)}
            >
              打开任务
            </button>
          </div>
          {node.actor && (
            <small title={node.agent_version_id}>
              {node.actor} · 已冻结角色版本
            </small>
          )}
          {node.reused_from && (
            <div className="workflow-actions">
              <small className="muted">
                本轮此步骤沿用已有成果，没有发起新的模型尝试。
              </small>
              <button
                type="button"
                className="button ghost small"
                onClick={() => onOpenRun(node.reused_from!.run_id)}
              >
                查看来源运行
              </button>
            </div>
          )}
          {node.reason && <ErrorNote message={node.reason.message} />}
          {!!node.inputs.length && (
            <div className="workflow-actions" aria-label="已绑定输入">
              {node.inputs.map((input) =>
                input.artifact_id ? (
                  <button
                    className="button"
                    key={input.input_key}
                    onClick={() => setArtifactId(input.artifact_id!)}
                  >
                    {input.input_key}
                    {input.version ? ` · v${input.version}` : ""}
                  </button>
                ) : (
                  <small key={input.input_key}>{input.input_key}</small>
                ),
              )}
            </div>
          )}
          {node.output && (
            <button
              className="button"
              onClick={() => setArtifactId(node.output!.id)}
            >
              查看成果 · v{node.output.version}
            </button>
          )}
          {node.submission && (
            <div className="workflow-record">
              {node.submission.action && (
                <strong>{labels[node.submission.action]}</strong>
              )}
              {node.submission.note && <p>{node.submission.note}</p>}
              {node.submission.unresolved_items?.map((item) => (
                <p key={item.key}>
                  {item.key} · {item.reason}
                </p>
              ))}
              {node.submission.values && (
                <dl>
                  {Object.entries(node.submission.values).map(
                    ([key, value]) => (
                      <div key={key}>
                        <dt>
                          {node.fields.find((field) => field.key === key)
                            ?.label || key}
                        </dt>
                        <dd>
                          {typeof value === "boolean"
                            ? value
                              ? "是"
                              : "否"
                            : String(value ?? "")}
                        </dd>
                      </div>
                    ),
                  )}
                </dl>
              )}
            </div>
          )}
          {node.available_actions.includes("submit") && (
            <HumanInput node={node} run={run} onDone={refresh} />
          )}
          {node.available_actions.includes("decision") && (
            <Review node={node} run={run} onDone={refresh} />
          )}
          {node.available_actions
            .filter((action) => commandNames[action])
            .map((action) => (
              <button
                className="button"
                key={action}
                disabled={busy}
                onClick={() => void command(action, node)}
              >
                {commandNames[action]}
              </button>
            ))}
        </article>
      ))}
      {artifactId && (
        <ArtifactPreview
          identity={artifactId}
          close={() => setArtifactId("")}
        />
      )}
    </section>
  );
}
