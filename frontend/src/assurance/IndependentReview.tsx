import { useEffect, useRef, useState } from "react";
import { ApiError, post } from "../api";
import { AttachmentPreview } from "../attachments/AttachmentPreview";
import {
  refFor,
  selectorLabel,
  type AttachmentRef,
  type AttachmentSelector,
  type AttachmentSummary,
} from "../attachments/types";
import {
  DateText,
  ErrorNote,
  Field,
  Loading,
  Modal,
  Status,
} from "../components/ui";
import { useQuery } from "../hooks";
import type { Agent, RunStatus } from "../types";
import { ArtifactPreview } from "../conversations/ArtifactPreview";
import type {
  Conversation,
  ConversationDetail,
  Material,
  Reference,
} from "../conversations/types";
import "./independent-review.css";

export type ReviewArtifact = {
  id: string;
  title: string;
  version: number;
  output_slot: string;
  producer_step_id?: string | null;
  validation: Record<string, unknown>;
};

type SourceKind = "artifact" | "material" | "attachment";
type ReviewSource = {
  kind: SourceKind;
  id: string;
  label: string;
  version?: number | null;
  selector?: AttachmentSelector | null;
};
type SelectedSource = ReviewSource & { ref?: AttachmentRef };
type ReviewPayload = {
  artifact_id: string;
  agent_version_id: string;
  instruction: string;
  constraints: string[];
  artifact_ids: string[];
  material_ids: string[];
  attachment_refs: AttachmentRef[];
};
type ReviewPreview = {
  preview_hash: string;
  reviewer_name: string;
  sources: ReviewSource[];
  estimated_input_tokens: number;
  constraints?: string[];
};
export type ReviewReceipt = {
  id: string;
  artifact_id: string;
  reviewer_name: string;
  review_conversation_id: string;
  status: RunStatus | "blocked";
  output_artifact_id: string | null;
  output_message_id?: string | null;
  created_at: number;
  sources: ReviewSource[];
};

const sourceLabels: Record<SourceKind, string> = {
  artifact: "成果",
  material: "材料",
  attachment: "附件",
};
const pendingStates = new Set<string>([
  "draft",
  "waiting_dependencies",
  "queued",
  "running",
  "pause_requested",
  "paused",
  "cancel_requested",
]);
const maxSources = 12;
const reviewPath = (conversationId: string) =>
  `/conversations/${conversationId}/independent-reviews`;
const sourceKey = (source: SelectedSource) =>
  `${source.kind}:${source.ref?.version_id ?? source.id}`;

export function isReviewableArtifact(artifact: ReviewArtifact) {
  return (
    artifact.validation.delivery_status === "submitted" &&
    artifact.validation.nonempty !== false &&
    !artifact.output_slot.startsWith("interrupted-")
  );
}

function sourceText(source: ReviewSource) {
  return source.label + (source.version == null ? "" : ` · v${source.version}`);
}

function MaterialsPicker({
  task,
  conversations,
  artifactId,
  selected,
  disabled,
  onSelect,
}: {
  task: ConversationDetail;
  conversations: Conversation[];
  artifactId: string;
  selected: SelectedSource[];
  disabled: boolean;
  onSelect: (next: SelectedSource[]) => void;
}) {
  const [origin, setOrigin] = useState(task.id);
  const [attachmentPreview, setAttachmentPreview] = useState<
    AttachmentSummary | undefined
  >();
  const attachments = useQuery<AttachmentSummary[]>(
    `/conversations/${task.id}/attachments`,
  );
  const artifacts = useQuery<ReviewArtifact[]>(
    `/conversations/${origin}/artifacts?current=false`,
  );
  const materials = useQuery<{ id: string; materials: Material[] }>(
    origin === task.id ? null : `/conversations/${origin}`,
  );
  const otherTasks = conversations.filter(
    (item) =>
      item.kind === "workspace" &&
      !item.deleted_at &&
      item.id !== task.id &&
      Boolean(task.project_id) &&
      item.project_id === task.project_id,
  );
  const choices: SelectedSource[] = [
    ...(artifacts.data ?? [])
      .filter((item) => item.id !== artifactId && isReviewableArtifact(item))
      .map((item) => ({
        id: item.id,
        label: item.title,
        version: item.version,
        kind: "artifact" as const,
      })),
    ...(origin === task.id
      ? task.materials
      : materials.data?.id === origin
        ? materials.data.materials
        : []
    ).map((item) => ({
      id: item.id,
      label: item.name,
      kind: "material" as const,
    })),
  ];
  const readableAttachments = (attachments.data ?? []).filter(
    (item) =>
      item.representation &&
      ["ready", "partial"].includes(item.representation.status),
  );
  const currentAttachment = selected.find(
    (item) => item.ref?.version_id === attachmentPreview?.version_id,
  );
  const loading =
    artifacts.loading || (origin !== task.id && materials.loading);
  function option(source: SelectedSource, item?: AttachmentSummary) {
    const key = sourceKey(source);
    const checked = selected.find((entry) => sourceKey(entry) === key);
    return (
      <div className="independent-review-option" key={key}>
        <label className="work-choice">
          <input
            type="checkbox"
            checked={!!checked}
            disabled={
              disabled ||
              (!checked &&
                selected.filter((entry) => entry.kind === source.kind).length >=
                  maxSources)
            }
            onChange={() =>
              onSelect(
                checked
                  ? selected.filter((entry) => sourceKey(entry) !== key)
                  : [...selected, source],
              )
            }
          />
          <span>{sourceText(source)}</span>
        </label>
        {item && checked?.ref && (
          <button
            type="button"
            className="button ghost small"
            disabled={disabled}
            onClick={() => setAttachmentPreview(item)}
          >
            {selectorLabel(checked.ref.selector)} · 预览与范围
          </button>
        )}
      </div>
    );
  }
  return (
    <div className="independent-review-picker">
      {otherTasks.length > 0 && (
        <Field label="成果和材料所在任务">
          <select
            value={origin}
            disabled={disabled}
            onChange={(event) => setOrigin(event.target.value)}
          >
            <option value={task.id}>当前任务</option>
            {otherTasks.map((item) => (
              <option key={item.id} value={item.id}>
                {item.title}
              </option>
            ))}
          </select>
        </Field>
      )}
      <ErrorNote
        message={artifacts.error || materials.error || attachments.error}
      />
      {loading ? (
        <Loading />
      ) : choices.length ? (
        <div className="independent-review-options">
          {choices.map((item) => option(item))}
        </div>
      ) : (
        !artifacts.error &&
        !materials.error && (
          <p className="muted">这个任务没有可选的其他成果或材料。</p>
        )
      )}
      <h4>当前任务的已解析附件</h4>
      {attachments.loading ? (
        <Loading />
      ) : readableAttachments.length ? (
        <div className="independent-review-options">
          {readableAttachments.map((item) =>
            option(
              {
                id: item.id,
                label: item.name,
                version: item.version,
                kind: "attachment",
                ref: refFor(item),
              },
              item,
            ),
          )}
        </div>
      ) : (
        !attachments.error && <p className="muted">当前任务没有可用附件。</p>
      )}
      {attachmentPreview && currentAttachment?.ref && (
        <AttachmentPreview
          item={attachmentPreview}
          reference={currentAttachment.ref}
          onChange={(ref) =>
            onSelect(
              selected.map((entry) =>
                entry === currentAttachment ? { ...entry, ref } : entry,
              ),
            )
          }
          onClose={() => setAttachmentPreview(undefined)}
        />
      )}
    </div>
  );
}

export function IndependentReviewDialog({
  artifact,
  task,
  conversations,
  agents,
  onClose,
  onStarted,
}: {
  artifact: ReviewArtifact;
  task: ConversationDetail;
  conversations: Conversation[];
  agents: Agent[];
  onClose: () => void;
  onStarted: (record: ReviewReceipt) => void;
}) {
  const [agentId, setAgentId] = useState("");
  const [version, setVersion] = useState("");
  const [question, setQuestion] = useState("");
  const [constraintsText, setConstraintsText] = useState("");
  const [selected, setSelected] = useState<SelectedSource[]>([]);
  const [showSources, setShowSources] = useState(false);
  const [preview, setPreview] = useState<ReviewPreview>();
  const [busy, setBusy] = useState<"preview" | "start">();
  const [error, setError] = useState<string>();
  const mutation = useRef<{ payload: string; key: string } | undefined>(
    undefined,
  );
  const versions = useQuery<{ id: string; version: number }[]>(
    agentId ? `/assurance/agents/${agentId}/versions` : null,
  );
  const author = task.executions
    .flatMap((execution) => execution.steps)
    .find(
      (step) =>
        step.artifact_id === artifact.id ||
        (artifact.producer_step_id && step.id === artifact.producer_step_id),
    )?.agent_id;
  const reviewer = agents.find((agent) => agent.id === agentId);
  const availableReviewers = agents.filter((agent) => agent.id !== author);
  const constraints = constraintsText
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const invalidConstraints =
    constraints.length > 12 || constraints.some((line) => line.length > 500);
  const payload: ReviewPayload = {
    artifact_id: artifact.id,
    agent_version_id: version,
    instruction: question.trim(),
    constraints,
    artifact_ids: selected
      .filter((source) => source.kind === "artifact")
      .map((source) => source.id),
    material_ids: selected
      .filter((source) => source.kind === "material")
      .map((source) => source.id),
    attachment_refs: selected.flatMap((source) =>
      source.ref ? [source.ref] : [],
    ),
  };
  function changeDraft() {
    setPreview(undefined);
    setError(undefined);
  }
  async function prepare() {
    if (busy || !version || invalidConstraints) return;
    setBusy("preview");
    changeDraft();
    try {
      setPreview(
        await post<ReviewPreview>(reviewPath(task.id) + "/preview", payload),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "复核预览失败");
    } finally {
      setBusy(undefined);
    }
  }
  async function start() {
    if (busy || !preview) return;
    const prepared = { ...payload, preview_hash: preview.preview_hash };
    const fingerprint = JSON.stringify(prepared);
    if (mutation.current?.payload !== fingerprint)
      mutation.current = { payload: fingerprint, key: crypto.randomUUID() };
    setBusy("start");
    setError(undefined);
    try {
      onStarted(
        await post<ReviewReceipt>(reviewPath(task.id), prepared, {
          "Idempotency-Key": mutation.current.key,
        }),
      );
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409)
        setPreview(undefined);
      setError(cause instanceof Error ? cause.message : "无法启动复核");
    } finally {
      setBusy(undefined);
    }
  }
  return (
    <Modal title="发起独立复核" onClose={onClose} wide dismissible={!busy}>
      <div className="independent-review">
        <p className="muted">
          复核成果将交到新的子任务。该子任务读取指定成果、复核要求和你明确选中的补充资料。
        </p>
        <p className="independent-review-target">
          <strong>{artifact.title}</strong> <small>v{artifact.version}</small>
        </p>
        <div className="form-grid">
          <Field label="复核智能体">
            <select
              value={agentId}
              disabled={!!busy}
              onChange={(event) => {
                const id = event.target.value;
                setAgentId(id);
                setVersion(
                  agents.find((agent) => agent.id === id)?.version_id ?? "",
                );
                changeDraft();
              }}
            >
              <option value="">选择与成果作者不同的智能体</option>
              {availableReviewers.map((agent) => (
                <option value={agent.id} key={agent.id}>
                  {agent.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="复核智能体版本">
            <select
              value={version}
              disabled={!reviewer || !!busy}
              onChange={(event) => {
                setVersion(event.target.value);
                changeDraft();
              }}
            >
              <option value="">选择已发布版本</option>
              {reviewer && (
                <option value={reviewer.version_id}>
                  v{reviewer.revision} · 当前
                </option>
              )}
              {reviewer &&
                versions.data
                  ?.filter((item) => item.id !== reviewer.version_id)
                  .map((item) => (
                    <option value={item.id} key={item.id}>
                      v{item.version}
                    </option>
                  ))}
            </select>
          </Field>
        </div>
        {!availableReviewers.length && (
          <p className="muted">需要另一位已发布的智能体才能发起独立复核。</p>
        )}
        <Field label="复核问题">
          <textarea
            rows={3}
            maxLength={3000}
            placeholder="最希望复核人核对什么？"
            value={question}
            disabled={!!busy}
            onChange={(event) => {
              setQuestion(event.target.value);
              changeDraft();
            }}
          />
        </Field>
        <Field label="硬约束" help="每行一条，最多 12 条，每条最多 500 字。">
          <textarea
            rows={2}
            maxLength={6011}
            placeholder="例如只能根据提供的资料核对金额和假设"
            value={constraintsText}
            disabled={!!busy}
            aria-invalid={invalidConstraints}
            onChange={(event) => {
              setConstraintsText(event.target.value);
              changeDraft();
            }}
          />
        </Field>
        {invalidConstraints && (
          <ErrorNote message="请将硬约束调整为最多 12 行，每行最多 500 字。" />
        )}
        <details onToggle={(event) => setShowSources(event.currentTarget.open)}>
          <summary>
            指定补充资料{selected.length ? `（${selected.length}）` : ""}
          </summary>
          {showSources && (
            <MaterialsPicker
              task={task}
              conversations={conversations}
              artifactId={artifact.id}
              selected={selected}
              disabled={!!busy}
              onSelect={(next) => {
                setSelected(next);
                changeDraft();
              }}
            />
          )}
        </details>
        {!!selected.length && (
          <ul className="independent-review-selected" aria-label="已选补充资料">
            {selected.map((source) => (
              <li key={sourceKey(source)}>
                <span>
                  {sourceLabels[source.kind]} · {sourceText(source)}
                  {source.ref ? ` · ${selectorLabel(source.ref.selector)}` : ""}
                </span>
                <button
                  type="button"
                  className="button ghost small"
                  aria-label={`移除 ${source.label}`}
                  disabled={!!busy}
                  onClick={() => {
                    setSelected(selected.filter((item) => item !== source));
                    changeDraft();
                  }}
                >
                  移除
                </button>
              </li>
            ))}
          </ul>
        )}
        <ErrorNote message={error || versions.error} />
        {preview && (
          <section
            className="independent-review-preview"
            aria-label="冻结输入预览"
          >
            <h3>冻结输入预览</h3>
            <p>
              {preview.reviewer_name} · 预计输入{" "}
              {preview.estimated_input_tokens.toLocaleString()} tokens
            </p>
            {!!preview.constraints?.length && (
              <details>
                <summary>冻结的硬约束（{preview.constraints.length}）</summary>
                <ul>
                  {preview.constraints.map((constraint, index) => (
                    <li key={index}>{constraint}</li>
                  ))}
                </ul>
              </details>
            )}
            <ul>
              {preview.sources.map((source, index) => (
                <li key={`${source.kind}:${source.id}:${index}`}>
                  {sourceLabels[source.kind]} · {sourceText(source)}
                  {source.selector
                    ? ` · ${selectorLabel(source.selector)}`
                    : ""}
                </li>
              ))}
            </ul>
          </section>
        )}
        <div className="modal-actions">
          <button
            type="button"
            className={preview ? "button secondary" : "button primary"}
            disabled={!!busy || !version || invalidConstraints}
            onClick={() => void prepare()}
          >
            {busy === "preview" ? "正在预览…" : "预览复核输入"}
          </button>
          {preview && (
            <button
              type="button"
              className="button primary"
              disabled={!!busy}
              onClick={() => void start()}
            >
              {busy === "start" ? "正在启动…" : "确认启动复核"}
            </button>
          )}
        </div>
      </div>
    </Modal>
  );
}

export function IndependentReviewHistory({
  conversationId,
  latest,
  onOpenTask,
  onQuote,
}: {
  conversationId: string;
  latest?: ReviewReceipt;
  onOpenTask: (id: string) => void;
  onQuote?: (reference: Reference) => void;
}) {
  const [poll, setPoll] = useState(false);
  const [artifactId, setArtifactId] = useState<string>();
  const records = useQuery<ReviewReceipt[]>(
    reviewPath(conversationId),
    poll ? 2400 : 0,
  );
  const { refresh } = records;
  useEffect(() => {
    if (latest) refresh();
  }, [latest, refresh]);
  const foundLatest =
    latest && records.data?.some((entry) => entry.id === latest.id);
  const items =
    latest && !foundLatest
      ? [latest, ...(records.data ?? [])]
      : (records.data ?? []);
  const pending = items.some((record) => pendingStates.has(record.status));
  useEffect(() => {
    setPoll(pending);
  }, [pending]);
  if (!items.length) return <ErrorNote message={records.error} />;
  return (
    <section className="independent-review-history" aria-label="独立复核记录">
      <h3>独立复核记录</h3>
      <ErrorNote message={records.error} />
      {items.map((record) => {
        const target = record.sources.find(
          (source) =>
            source.kind === "artifact" && source.id === record.artifact_id,
        );
        return (
          <section key={record.id} className="independent-review-preview">
            <div className="independent-review-actions">
              <strong>{record.reviewer_name}</strong>
              {record.status === "blocked" ? (
                <span className="status">已阻塞</span>
              ) : (
                <Status value={record.status} />
              )}
            </div>
            <small className="muted">
              {target && <>{sourceText(target)} · </>}
              <DateText value={record.created_at} />
            </small>
            <div className="independent-review-actions">
              <button
                type="button"
                className="button secondary small"
                onClick={() => onOpenTask(record.review_conversation_id)}
              >
                打开复核子任务
              </button>
              {record.output_artifact_id && (
                <>
                  <button
                    type="button"
                    className="button secondary small"
                    onClick={() => setArtifactId(record.output_artifact_id!)}
                  >
                    查看复核成果
                  </button>
                  {onQuote && (
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() =>
                        onQuote({
                          id: record.output_artifact_id!,
                          kind: "artifact",
                          title: `${record.reviewer_name}的复核成果`,
                          conversation_id: record.review_conversation_id,
                        })
                      }
                    >
                      引用复核成果
                    </button>
                  )}
                </>
              )}
            </div>
          </section>
        );
      })}
      {artifactId && (
        <ArtifactPreview
          id={artifactId}
          onClose={() => setArtifactId(undefined)}
        />
      )}
    </section>
  );
}
