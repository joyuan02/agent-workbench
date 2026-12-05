import { useState } from "react";
import { ArtifactPreview } from "../../conversations/ArtifactPreview";
import {
  selectorLabel,
  type AttachmentSelector,
} from "../../attachments/types";
import { ErrorNote, Loading, Modal } from "../../components/ui";
import { useQuery } from "../../hooks";
import { labels, type RunSummary } from "./types";

type FrozenRole = {
  name: string | null;
  agent_version_id: string | null;
  version: number | null;
  model: { provider: string | null; name: string | null } | null;
  skills: { id: string; name: string | null }[];
};
type ComparisonStep = {
  status: string | null;
  conversation_id: string | null;
  role: FrozenRole | null;
  producer?: FrozenRole | null;
  inputs: {
    key: string;
    kind: string;
    id: string | null;
    version: number | null;
    conversation_id: string | null;
    selector: AttachmentSelector | null;
    content_hash: string | null;
    upstream_node_key?: string | null;
    include_images?: boolean | null;
    unavailable?: boolean;
  }[];
  outputs: {
    id: string;
    title: string | null;
    version: number | null;
    content_hash: string | null;
  }[];
  decision: {
    action: string | null;
    artifact_id: string | null;
    reason_recorded: boolean | null;
    unresolved_items?: {
      key: string;
      reason_recorded: boolean;
      next_action_recorded: boolean;
    }[];
  } | null;
  human_input?: { id: string; created_at: number; field_count: number } | null;
  unresolved: { code: string | null; reason_recorded: boolean | null } | null;
  unavailable: string[];
};
type Comparison = {
  steps: {
    key: string;
    title: string;
    kind: string;
    change: "added" | "removed" | "changed" | "unchanged" | "unknown";
    changed_fields: string[];
    output_content_change?:
      "same" | "changed" | "added" | "removed" | "unknown" | "none";
    before: ComparisonStep | null;
    after: ComparisonStep | null;
  }[];
};

const comparisonLabels: Record<Comparison["steps"][number]["change"], string> =
  {
    added: "新增步骤",
    removed: "已移除步骤",
    changed: "存在变化",
    unchanged: "记录相同",
    unknown: "记录不足",
  };
const fieldLabels: Record<string, string> = {
  node: "步骤",
  scope: "资料范围",
  title: "步骤名称",
  kind: "步骤类型",
  conversation_id: "任务",
  role: "智能体版本",
  model: "模型",
  skills: "Skills",
  producer: "成果执行者",
  producer_model: "成果使用的模型",
  producer_skills: "成果使用的 Skills",
  inputs: "来源",
  input_content: "来源内容",
  outputs: "成果",
  output_content: "成果正文",
  decision: "人工决定",
  unresolved: "待处理事项",
  human_input: "人工输入",
  status: "运行状态",
};
const sourceLabels: Record<string, string> = {
  artifact: "成果",
  material: "材料",
  attachment: "附件",
  human_input: "人工输入",
};

export function runLabel(run: RunSummary) {
  return `${new Date(run.created_at * 1000).toLocaleString()} · ${labels[run.status] ?? run.status} · ${run.id.slice(0, 8)}`;
}

function RoleDetails({ role }: { role: FrozenRole }) {
  return (
    <div className="workflow-comparison-role">
      <span>
        {role.name ?? "名称未记录"}
        {role.version == null ? "" : ` · v${role.version}`}
      </span>
      {role.model?.name && <small>{role.model.name}</small>}
      {!!role.skills.length && (
        <small>
          {role.skills.map((skill) => skill.name ?? "已冻结 Skill").join("、")}
        </small>
      )}
    </div>
  );
}

function StepDetails({
  name,
  step,
  onArtifact,
  onTask,
}: {
  name: string;
  step: ComparisonStep | null;
  onArtifact: (id: string) => void;
  onTask: (id: string) => void;
}) {
  return (
    <section className="workflow-comparison-side" aria-label={name}>
      <h5>{name}</h5>
      {!step ? (
        <p className="muted">此轮没有该步骤</p>
      ) : (
        <>
          <span className="workflow-status">
            {step.status ? (labels[step.status] ?? step.status) : "未记录状态"}
          </span>
          {step.role && <RoleDetails role={step.role} />}
          {step.producer &&
            step.producer.agent_version_id !== step.role?.agent_version_id && (
              <div>
                <strong>成果执行者</strong>
                <RoleDetails role={step.producer} />
              </div>
            )}
          {!!step.inputs.length && (
            <div>
              <strong>来源</strong>
              <ul>
                {step.inputs.map((input) => (
                  <li key={input.key}>
                    {input.key} · {sourceLabels[input.kind] ?? input.kind}
                    {input.version == null ? "" : ` · v${input.version}`}
                    {input.selector
                      ? ` · ${selectorLabel(input.selector)}`
                      : ""}
                    {input.include_images ? " · 含图像" : ""}
                    {input.upstream_node_key
                      ? ` · ${input.upstream_node_key}`
                      : ""}
                    {input.unavailable ? (
                      <small className="muted"> · 来源不可用</small>
                    ) : input.kind === "artifact" && input.id ? (
                      <button
                        type="button"
                        className="button ghost small"
                        onClick={() => onArtifact(input.id!)}
                      >
                        查看来源成果
                      </button>
                    ) : (
                      input.conversation_id && (
                        <button
                          type="button"
                          className="button ghost small"
                          onClick={() => onTask(input.conversation_id!)}
                        >
                          打开来源任务
                        </button>
                      )
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {!!step.outputs.length && (
            <div>
              <strong>成果</strong>
              <ul>
                {step.outputs.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => onArtifact(item.id)}
                    >
                      {item.title ?? "查看成果"}
                      {item.version == null ? "" : ` · v${item.version}`}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {step.decision && (
            <div>
              <strong>人工决定</strong>{" "}
              {step.decision.action
                ? (labels[step.decision.action] ?? step.decision.action)
                : "已提交人工输入"}
              {step.decision.reason_recorded ? " · 已记录说明" : ""}
              {step.decision.artifact_id && (
                <button
                  type="button"
                  className="button ghost small"
                  onClick={() => onArtifact(step.decision!.artifact_id!)}
                >
                  查看确认版本
                </button>
              )}
              {!!step.decision.unresolved_items?.length && (
                <ul>
                  {step.decision.unresolved_items.map((item) => (
                    <li key={item.key}>
                      {item.key}
                      {item.next_action_recorded ? " · 已记录后续行动" : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {step.human_input && (
            <p>
              <strong>人工输入</strong> · 已提交 {step.human_input.field_count}{" "}
              项
            </p>
          )}
          {step.unresolved && (
            <p className="muted">
              待处理事项
              {step.unresolved.reason_recorded
                ? "有记录，详情见原运行。"
                : "的说明未记录。"}
            </p>
          )}
          {!!step.unavailable.length && (
            <small className="muted">
              部分记录不可用 ·{" "}
              {step.unavailable
                .map((field) => fieldLabels[field] ?? field)
                .join("、")}
            </small>
          )}
        </>
      )}
    </section>
  );
}

export function WorkflowComparison({
  runs,
  selectedId,
  onClose,
  onOpenRun,
  onOpenTask,
}: {
  runs: RunSummary[];
  selectedId: string;
  onClose: () => void;
  onOpenRun: (id: string) => void;
  onOpenTask: (id: string) => void;
}) {
  const finished = runs.filter((run) => run.finished_at != null);
  const selected = finished.find((run) => run.id === selectedId);
  const [after, setAfter] = useState(selected?.id ?? "");
  const [before, setBefore] = useState(
    selected?.change_baseline_run_id ?? selected?.predecessor_run_id ?? "",
  );
  const [submitted, setSubmitted] = useState<{
    before: string;
    after: string;
  }>();
  const [showAll, setShowAll] = useState(false);
  const [artifactId, setArtifactId] = useState("");
  const comparison = useQuery<Comparison>(
    submitted
      ? `/project-workflow-runs/${submitted.after}/comparison?against=${encodeURIComponent(submitted.before)}`
      : null,
  );
  const steps = comparison.data?.steps ?? [];
  const shown = showAll
    ? steps
    : steps.filter((step) => step.change !== "unchanged");

  return (
    <Modal title="比较工作流运行" onClose={onClose} wide>
      <div className="workflow-stack">
        <div className="workflow-comparison-grid">
          <label>
            基线运行
            <select
              value={before}
              onChange={(event) => {
                setBefore(event.target.value);
                setSubmitted(undefined);
              }}
            >
              <option value="">选择已结束运行</option>
              {finished.map((run) => (
                <option key={run.id} value={run.id}>
                  {runLabel(run)}
                </option>
              ))}
            </select>
          </label>
          <label>
            对照运行
            <select
              value={after}
              onChange={(event) => {
                setAfter(event.target.value);
                setSubmitted(undefined);
              }}
            >
              <option value="">选择已结束运行</option>
              {finished.map((run) => (
                <option key={run.id} value={run.id}>
                  {runLabel(run)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {before && before === after && (
          <p className="muted">请选择两次不同的运行。</p>
        )}
        <div className="workflow-actions">
          <button
            type="button"
            className="button primary"
            disabled={
              !before ||
              !after ||
              before === after ||
              Boolean(submitted && comparison.loading)
            }
            onClick={() => {
              if (submitted?.before === before && submitted.after === after)
                comparison.refresh();
              else setSubmitted({ before, after });
            }}
          >
            查看对比
          </button>
          {submitted && comparison.data && (
            <>
              <button
                type="button"
                className="button ghost"
                onClick={() => onOpenRun(submitted.before)}
              >
                打开基线运行
              </button>
              <button
                type="button"
                className="button ghost"
                onClick={() => onOpenRun(submitted.after)}
              >
                打开对照运行
              </button>
            </>
          )}
        </div>
        {submitted && comparison.loading && <Loading />}
        {submitted && <ErrorNote message={comparison.error} />}
        {submitted && comparison.data && (
          <>
            <label className="workflow-check">
              <input
                type="checkbox"
                checked={showAll}
                onChange={(event) => setShowAll(event.target.checked)}
              />
              显示记录相同的步骤
            </label>
            {!shown.length && (
              <p className="muted">可比较的冻结记录没有差异。</p>
            )}
            {shown.map((step) => (
              <article key={step.key} className="workflow-card workflow-stack">
                <div className="workflow-actions">
                  <h4>{step.title}</h4>
                  <span className="workflow-status">
                    {comparisonLabels[step.change]}
                  </span>
                </div>
                {!!step.changed_fields.length && (
                  <small className="muted">
                    变化项 ·{" "}
                    {step.changed_fields
                      .map((field) => fieldLabels[field] ?? field)
                      .join("、")}
                  </small>
                )}
                {step.output_content_change &&
                  ["changed", "same"].includes(step.output_content_change) && (
                    <small className="muted">
                      {step.output_content_change === "same"
                        ? "已记录的成果正文相同"
                        : "已记录的成果正文有变化"}
                    </small>
                  )}
                <div className="workflow-comparison-grid">
                  <StepDetails
                    name="基线"
                    step={step.before}
                    onArtifact={setArtifactId}
                    onTask={onOpenTask}
                  />
                  <StepDetails
                    name="对照"
                    step={step.after}
                    onArtifact={setArtifactId}
                    onTask={onOpenTask}
                  />
                </div>
              </article>
            ))}
          </>
        )}
        {artifactId && (
          <ArtifactPreview id={artifactId} onClose={() => setArtifactId("")} />
        )}
      </div>
    </Modal>
  );
}
