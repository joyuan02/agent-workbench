import { MentionEditor } from "./MentionEditor";
import type { Agent } from "../types";
import { useEffect, useRef, useState } from "react";
import { ArrowUp, FolderOpen, Paperclip, Plus, Square, X } from "lucide-react";
import { useExecutionAction } from "./useExecutionAction";
import { request } from "../api";
import { ErrorNote, Modal } from "../components/ui";
import { ReferencePicker } from "./ReferencePicker";
import { StepList } from "./ExecutionCard";
import { AssociateTaskDialog } from "../resources/DiagnosticPanel";
import type { ContextPolicy, DiagnosticCase } from "../resources/types";
import { AttachmentPanel } from "../attachments/AttachmentPanel";
import { useAttachments } from "../attachments/useAttachments";
import { useVisionAvailability } from "../attachments/useVisionAvailability";
import { ExecutionPolicyEditor, executionMode } from "./ExecutionPolicy";
import { isDesktop } from "../desktop/bridge";
import { ProjectFilesDialog } from "../desktop/ProjectFilesDialog";
import type {
  ConversationDetail,
  Execution,
  Plan,
  Reference,
  TaskRequest,
  Mention,
} from "./types";

type ComposerProps = {
  conversation: ConversationDetail;
  agents: Agent[];
  quote?: Reference;
  onQuoteUsed: () => void;
  initialText?: string;
  onInitialUsed: () => void;
  onSent: () => void;
  onConfigureResearch?: () => void;
};
const textDrafts = new Map<string, { content: string; mentions: Mention[] }>();
const pendingSends = new Map<string, { fingerprint: string; key: string }>();
function storedExtras(id: string): {
  refs: Reference[];
  waits: { id: string; title: string }[];
} {
  try {
    const data = JSON.parse(
      sessionStorage.getItem("workbench-composer-inputs-" + id) ?? "{}",
    );
    return {
      refs: Array.isArray(data.refs) ? data.refs : [],
      waits: Array.isArray(data.waits) ? data.waits : [],
    };
  } catch {
    return { refs: [], waits: [] };
  }
}
function storedDraft(
  id: string,
): { content: string; mentions: Mention[] } | undefined {
  try {
    const value = JSON.parse(
      sessionStorage.getItem("workbench-draft-" + id) ?? "null",
    );
    return value &&
      typeof value.content === "string" &&
      Array.isArray(value.mentions)
      ? value
      : undefined;
  } catch {
    return undefined;
  }
}

export function Composer(props: ComposerProps) {
  return <ConversationComposer key={props.conversation.id} {...props} />;
}

function ConversationComposer({
  conversation,
  agents,
  quote,
  onQuoteUsed,
  initialText,
  onInitialUsed,
  onSent,
  onConfigureResearch,
}: ComposerProps) {
  const [content, setContent] = useState(
    () =>
      textDrafts.get(conversation.id)?.content ??
      storedDraft(conversation.id)?.content ??
      "",
  );
  const [mentions, setMentions] = useState<Mention[]>(
    () =>
      textDrafts.get(conversation.id)?.mentions ??
      storedDraft(conversation.id)?.mentions ??
      [],
  );
  const attachments = useAttachments(conversation.id);
  const [projectFiles, setProjectFiles] = useState(false);
  const desktopProject =
    isDesktop() && conversation.kind === "workspace"
      ? conversation.project_id
      : null;
  const [recipients, setRecipients] = useState<string[]>([]);
  const vision = useVisionAvailability(
    conversation,
    recipients,
    mentions,
    attachments.selected.length > 0,
  );
  const [intent, setIntent] = useState<"auto" | "independent" | "new_round">(
    "auto",
  );
  const [scope, setScope] = useState<ContextPolicy["mode"]>(
    conversation.run_settings.context_policy?.mode ?? "shared",
  );
  const independent = scope !== "shared";
  const [casePicker, setCasePicker] = useState(false);
  const [cases, setCases] = useState<DiagnosticCase[]>([]);
  const [inheritWaits, setInheritWaits] = useState(false);
  const [execute, setExecute] = useState(true);
  const [policy, setPolicy] = useState({
    execution_mode: executionMode(conversation.run_settings),
    max_calls: conversation.run_settings.max_calls ?? 12,
  });
  const inheritedPolicy = useRef(policy);
  useEffect(() => {
    const previous = inheritedPolicy.current;
    const next = {
      execution_mode: executionMode(conversation.run_settings),
      max_calls: conversation.run_settings.max_calls ?? 12,
    };
    inheritedPolicy.current = next;
    setPolicy((value) =>
      value.execution_mode === previous.execution_mode &&
      value.max_calls === previous.max_calls
        ? next
        : value,
    );
  }, [
    conversation.run_settings.execution_mode,
    conversation.run_settings.max_calls,
  ]);
  const [refs, setRefs] = useState<Reference[]>(
    () => storedExtras(conversation.id).refs,
  );
  const [waits, setWaits] = useState<{ id: string; title: string }[]>(
    () => storedExtras(conversation.id).waits,
  );
  useEffect(() => {
    try {
      sessionStorage.setItem(
        "workbench-composer-inputs-" + conversation.id,
        JSON.stringify({ refs, waits }),
      );
    } catch {
      /* Input selections also remain in memory during this visit. */
    }
  }, [conversation.id, refs, waits]);
  const [picker, setPicker] = useState(false);
  const [preview, setPreview] = useState<Plan>();
  const [error, setError] = useState<string>();
  const controlled =
    conversation.kind === "private"
      ? conversation.executions.find(
          (e) => e.id === conversation.control_execution_id,
        )
      : undefined;
  const stopping = controlled?.status === "cancel_requested";
  const control = useExecutionAction(controlled?.id ?? "", onSent);
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [draftNote, setDraftNote] = useState<string>();
  const dragDepth = useRef(0);
  const alive = useRef(true);
  const sending = useRef<AbortController | null>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const pending = useRef<{ fingerprint: string; key: string } | null>(
    pendingSends.get(conversation.id) ?? null,
  );
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      sending.current?.abort();
    };
  }, []);
  useEffect(() => {
    textDrafts.set(conversation.id, { content, mentions });
    try {
      sessionStorage.setItem(
        "workbench-draft-" + conversation.id,
        JSON.stringify({ content, mentions }),
      );
    } catch {
      /* The in-memory draft remains usable when browser storage is full. */
    }
  }, [conversation.id, content, mentions]);
  useEffect(() => {
    if (quote) {
      setRefs((previous) =>
        previous.some((r) => r.id === quote.id)
          ? previous
          : [...previous, quote],
      );
      onQuoteUsed();
      textarea.current?.focus();
    }
  }, [quote, onQuoteUsed]);
  useEffect(() => {
    if (initialText) {
      setContent(initialText);
      setMentions(
        initialText === conversation.description
          ? conversation.description_mentions
          : [],
      );
      onInitialUsed();
      textarea.current?.focus();
    }
  }, [
    initialText,
    onInitialUsed,
    conversation.description,
    conversation.description_mentions,
  ]);
  const payload = (): TaskRequest => ({
    content,
    context_policy: { mode: scope },
    case_ids: cases.filter((c) => c.active).map((c) => c.id),
    inherit_wait_outputs: inheritWaits,
    intent,
    mentions,
    execute,
    recipient_ids: recipients,
    context_mode:
      independent || intent === "independent" ? "independent" : "discussion",
    message_ids: refs.filter((r) => r.kind === "message").map((r) => r.id),
    artifact_ids: refs.filter((r) => r.kind === "artifact").map((r) => r.id),
    material_ids: refs.filter((r) => r.kind === "material").map((r) => r.id),
    attachment_refs: attachments.selected.map((entry) => entry.ref),
    wait_for: waits.map((w) => w.id),
    ...policy,
  });
  const submit = async (check = false) => {
    if (!content.trim()) return;
    if (controlled && !check) {
      setError(
        "本轮仍在执行，请先停止本轮，确认停止后再发送；当前草稿已保留。",
      );
      return;
    }
    if (
      execute &&
      conversation.run_settings.research?.mode &&
      conversation.run_settings.research.mode !== "off" &&
      !conversation.run_settings.research.connection_id
    ) {
      setError(
        "已允许联网，但尚未选择联网服务。请选择连接并保存；消息草稿已保留。",
      );
      onConfigureResearch?.();
      return;
    }
    if (attachments.hasPending) {
      setDraftNote("草稿已保留在当前会话；附件就绪后请再次点击发送。");
      setError("有附件尚未就绪或上传未完成，请等待、重试或移除该附件。");
      return;
    }
    const controller = new AbortController();
    sending.current = controller;
    setBusy(true);
    setError(undefined);
    try {
      const data = payload();
      if (check) {
        const result = await request<Plan>(
          "/conversations/" + conversation.id + "/plan",
          {
            method: "POST",
            body: JSON.stringify(data),
            signal: controller.signal,
          },
        );
        if (alive.current && !controller.signal.aborted) setPreview(result);
        return;
      }
      const digest = JSON.stringify(data);
      if (pending.current?.fingerprint !== digest)
        pending.current = { fingerprint: digest, key: crypto.randomUUID() };
      pendingSends.set(conversation.id, pending.current);
      await request<Execution>(
        "/conversations/" + conversation.id + "/messages",
        {
          method: "POST",
          body: JSON.stringify(data),
          signal: controller.signal,
          headers: { "Idempotency-Key": pending.current.key },
        },
      );
      if (!alive.current || controller.signal.aborted) return;
      pending.current = null;
      pendingSends.delete(conversation.id);
      textDrafts.delete(conversation.id);
      attachments.clear();
      setDraftNote(undefined);
      setContent("");
      setIntent("auto");
      setMentions([]);
      setRefs([]);
      setWaits([]);
      setPreview(undefined);
      onSent();
    } catch (cause) {
      if (alive.current && !controller.signal.aborted)
        setError(cause instanceof Error ? cause.message : "发送失败");
    } finally {
      if (alive.current) setBusy(false);
      if (sending.current === controller) sending.current = null;
    }
  };
  const inactive = conversation.archived;
  return (
    <div
      className={"composer-shell" + (dragging ? " attachment-dragging" : "")}
      onDragEnter={(event) => {
        if (event.dataTransfer.types.includes("Files")) {
          event.preventDefault();
          dragDepth.current++;
          if (!inactive && !busy) setDragging(true);
        }
      }}
      onDragOver={(event) => {
        if (event.dataTransfer.types.includes("Files")) event.preventDefault();
      }}
      onDragLeave={(event) => {
        if (event.dataTransfer.types.includes("Files")) {
          dragDepth.current = Math.max(0, dragDepth.current - 1);
          if (!dragDepth.current) setDragging(false);
        }
      }}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        dragDepth.current = 0;
        setDragging(false);
        if (!inactive && !busy)
          attachments.addFiles(Array.from(event.dataTransfer.files));
      }}
      onPaste={(event) => {
        const images = Array.from(event.clipboardData.files).filter((value) =>
          value.type.startsWith("image/"),
        );
        if (images.length && !inactive && !busy) {
          event.preventDefault();
          attachments.addFiles(images);
        }
      }}
    >
      <ErrorNote message={error} />
      {cases.length > 0 && (
        <div className="composer-references">
          {cases.map((c) => (
            <span key={c.id}>
              {c.task_code} · {c.actions.length ? "指定操作" : "只读"}
              <button
                aria-label="移除任务关联"
                onClick={() => setCases(cases.filter((x) => x.id !== c.id))}
              >
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
      )}
      {(refs.length > 0 || waits.length > 0) && (
        <div className="composer-references">
          {refs.map((r) => (
            <span key={r.id}>
              {r.kind === "message" ? "引用 · " + r.author : r.name || r.title}
              <button
                aria-label="移除引用"
                onClick={() => setRefs(refs.filter((x) => x.id !== r.id))}
              >
                <X size={12} />
              </button>
            </span>
          ))}
          {waits.map((w) => (
            <span key={w.id}>
              等待 · {w.title}
              <button
                aria-label="移除依赖"
                onClick={() => setWaits(waits.filter((x) => x.id !== w.id))}
              >
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
      )}
      <AttachmentPanel
        controller={attachments}
        disabled={inactive || busy}
        vision={vision}
      />
      {projectFiles && desktopProject && (
        <ProjectFilesDialog
          projectId={desktopProject}
          destination={{
            conversationId: conversation.id,
            availableCount: Math.max(
              0,
              20 - attachments.selected.length - attachments.uploads.length,
            ),
            availableBytes: Math.max(
              0,
              100 * 1024 * 1024 -
                attachments.selected.reduce(
                  (sum, entry) => sum + entry.item.size,
                  0,
                ) -
                attachments.uploads.reduce((sum, entry) => sum + entry.size, 0),
            ),
            onImport: (items) => {
              attachments.selectImported(items);
              setProjectFiles(false);
            },
          }}
          onClose={() => setProjectFiles(false)}
        />
      )}
      {(attachments.hasPending || draftNote) && (
        <div className="attachment-draft-note">
          <span>{draftNote ?? "解析不会自动发送消息。"}</span>
          <button
            className="button ghost"
            onClick={() => {
              textDrafts.set(conversation.id, { content, mentions });
              setDraftNote(
                "草稿已保留在当前会话；刷新页面前请完成发送或复制正文。",
              );
            }}
          >
            保留草稿
          </button>
        </div>
      )}
      <div className="composer" aria-label="消息输入区">
        <MentionEditor
          agents={
            conversation.kind === "private"
              ? agents.filter((a) =>
                  conversation.members.some((m) => m.agent_id === a.id),
                )
              : agents
          }
          members={conversation.members}
          mentions={mentions}
          ref={textarea}
          aria-label="消息"
          compact
          maxLength={20000}
          rows={3}
          value={content}
          disabled={inactive}
          onChange={(value, refs) => {
            setContent(value);
            setMentions(refs);
          }}
          placeholder={
            inactive
              ? "已归档"
              : conversation.kind === "workspace" &&
                  conversation.stage !== "running"
                ? "补充要求，开始运行后执行…"
                : "输入消息，或用 @ 智能体安排协作…"
          }
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              if (!busy) void submit();
            }
          }}
        />
        <div className="composer-toolbar">
          <div>
            <button
              className="icon-button"
              aria-label="添加文件"
              title="添加文本、图片、PDF、Office 文档或 ZIP"
              disabled={inactive || busy}
              onClick={() => file.current?.click()}
            >
              <Paperclip size={17} />
            </button>
            {desktopProject && (
              <button
                className="icon-button"
                aria-label="项目文件"
                title="项目文件"
                disabled={inactive || busy}
                onClick={() => setProjectFiles(true)}
              >
                <FolderOpen size={17} />
              </button>
            )}
            <button
              className="icon-button"
              aria-label="引用或依赖"
              title="引用消息或设置执行依赖"
              disabled={inactive}
              onClick={() => setPicker(true)}
            >
              <Plus size={18} />
            </button>
            <button
              className={"composer-mode " + (independent ? "isolated" : "")}
              onClick={() =>
                setScope((v) =>
                  v === "shared"
                    ? "dependencies"
                    : v === "dependencies"
                      ? "strict"
                      : "shared",
                )
              }
              title="点击切换讨论、指定输入、严格独立；严格独立排除未开放的其他分支观点"
            >
              {scope === "strict"
                ? "严格独立"
                : independent
                  ? "指定输入"
                  : "当前讨论"}
            </button>

            <button
              className="composer-mode"
              onClick={() => setOptions((v) => !v)}
            >
              选项
            </button>
          </div>
          <div>
            {execute && (
              <button
                className="composer-mode"
                disabled={busy || !content.trim()}
                onClick={() => void submit(true)}
              >
                查看安排
              </button>
            )}
            <button
              className="send-button"
              aria-label={
                controlled
                  ? stopping
                    ? "正在停止本轮"
                    : controlled.status === "queued"
                      ? "取消本轮排队"
                      : "停止本轮"
                  : "发送"
              }
              title={
                controlled
                  ? stopping
                    ? "正在核对停止结果"
                    : "停止本轮"
                  : conversation.kind === "workspace" &&
                      conversation.stage !== "running"
                    ? "保存要求"
                    : "发送"
              }
              disabled={
                controlled
                  ? control.busy || stopping
                  : busy || inactive || !content.trim()
              }
              onClick={() =>
                controlled ? void control.act("cancel") : void submit()
              }
            >
              {controlled ? (
                <Square size={17} fill="currentColor" />
              ) : (
                <ArrowUp size={18} />
              )}
            </button>
          </div>
        </div>
        <ErrorNote message={control.error} />
        {controlled && (
          <small className="composer-stop-note">
            {stopping
              ? "正在核对停止结果，确认后可发送下一轮。"
              : "可停止本轮生成及后续步骤；草稿可继续编辑。"}
            {(conversation.queued_execution_count ?? 0) > 1
              ? ` 本会话另有 ${conversation.queued_execution_count! - (controlled.status === "queued" ? 1 : 0)} 条排队请求，可在执行卡分别取消。`
              : ""}
          </small>
        )}
        <input
          hidden
          type="file"
          ref={file}
          multiple
          accept=".txt,.md,.markdown,.json,.csv,.tsv,.py,.js,.jsx,.ts,.tsx,.yaml,.yml,.xml,.html,.css,.log,.toml,.ini,.sql,.sh,.c,.cpp,.h,.java,.go,.rs,.pdf,.doc,.docx,.xlsx,.pptx,.zip,.png,.jpg,.jpeg,.webp,.gif,.bmp,.tif,.tiff"
          disabled={inactive || busy}
          onChange={(e) => {
            attachments.addFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
        {options && (
          <div className="composer-options">
            {conversation.kind === "private" && (
              <button
                className="composer-mode composer-associated-task"
                onClick={() => setCasePicker(true)}
              >
                关联任务
              </button>
            )}
            {waits.length > 0 && (
              <label>
                <input
                  type="checkbox"
                  checked={inheritWaits}
                  onChange={(e) => setInheritWaits(e.target.checked)}
                />
                同时读取等待执行的正式成果
              </label>
            )}
            {conversation.kind === "workspace" && (
              <label>
                本次操作
                <select
                  aria-label="本次操作"
                  value={intent}
                  onChange={(e) => setIntent(e.target.value as typeof intent)}
                >
                  <option value="auto">自动识别（重试或补充）</option>
                  <option value="independent">独立提问</option>
                  <option value="new_round">新一轮安排</option>
                </select>
              </label>
            )}
            <div className="recipient-pills">
              <span>回复成员</span>
              {conversation.members.map((m) => (
                <label key={m.id}>
                  <input
                    type="checkbox"
                    checked={recipients.includes(m.id)}
                    onChange={(e) =>
                      setRecipients(
                        e.target.checked
                          ? [...recipients, m.id]
                          : recipients.filter((id) => id !== m.id),
                      )
                    }
                  />
                  {m.alias}
                </label>
              ))}
            </div>
            <label>
              <input
                type="checkbox"
                checked={!execute}
                onChange={(e) => setExecute(!e.target.checked)}
              />
              仅记录消息
            </label>
            <ExecutionPolicyEditor value={policy} onChange={setPolicy} />
          </div>
        )}
      </div>
      {picker && (
        <ReferencePicker
          onClose={() => setPicker(false)}
          onSelect={(r) =>
            setRefs((previous) =>
              previous.some((x) => x.id === r.id) ? previous : [...previous, r],
            )
          }
          onWait={(id, title) =>
            setWaits((previous) =>
              previous.some((w) => w.id === id)
                ? previous
                : [...previous, { id, title }],
            )
          }
        />
      )}
      {casePicker && (
        <AssociateTaskDialog
          conversation={conversation}
          onClose={() => setCasePicker(false)}
          onSelected={(c) => {
            setCases((previous) =>
              previous.some((x) => x.id === c.id) ? previous : [...previous, c],
            );
            setContent(
              (previous) =>
                previous ||
                `检查 ${c.task_code ?? c.target_title} 的进展与异常，先报告证据和建议。`,
            );
          }}
        />
      )}
      {preview && (
        <Modal title="执行安排" onClose={() => setPreview(undefined)}>
          {preview.notice && <p>{preview.notice}</p>}
          <p className="muted">
            {
              (
                {
                  retry: "重试失败节点",
                  resume: "恢复当前执行",
                  continue: "沿用当前安排",
                  new_round: "开始新一轮",
                  independent: "独立提问",
                  auto: "补充安排",
                } as Record<string, string>
              )[preview.operation ?? "auto"]
            }
          </p>
          <StepList steps={preview.steps} />
          {preview.warnings?.map((warning, index) => (
            <p className="notice" key={warning.code + index}>
              {warning.message}
            </p>
          ))}
          <p className="muted">
            {independent ? "仅本次输入" : "当前讨论快照"} ·{" "}
            {preview.execution_mode === "auto"
              ? "自动执行"
              : `模型请求次数上限 ${preview.max_calls}`}
          </p>
          <div className="modal-actions">
            <button
              className="button secondary"
              onClick={() => setPreview(undefined)}
            >
              继续编辑
            </button>
            <button
              className="button primary"
              disabled={busy}
              onClick={() => void submit()}
            >
              {conversation.kind === "workspace" &&
              conversation.stage !== "running"
                ? "保存要求"
                : "发送并执行"}
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
