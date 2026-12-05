import { useConversation } from "./useConversation";
import { TaskArtifacts } from "./TaskArtifacts";
import { MemoryDrawer } from "./MemoryDrawer";
import { StreamMessages } from "./StreamMessages";
import { MessageBody } from "./MessageBody";
import { CapabilityOperationProvider } from "../framework/CapabilityOperationContext";
import { MessageNavigation } from "../framework/MessageNavigation";
import type { ReviewNote } from "./deliveryTypes";
import type { Operation } from "../permissions/types";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Archive,
  Download,
  GitBranch,
  Quote,
  Settings2,
  Users,
  PanelRight,
  Trash2,
} from "lucide-react";
import { downloadArtifact, patch, request } from "../api";
import { useQuery } from "../hooks";
import type { Agent } from "../types";
import { ContextModal } from "../components/ContextModal";
import { DateText, ErrorNote, Loading, Markdown } from "../components/ui";
import { TaskPlanPreview } from "./TaskPlanPreview";
import { TaskControls } from "./TaskControls";
import { Composer } from "./Composer";
import { DiagnosticPanel } from "../resources/DiagnosticPanel";
import { ConversationEditor } from "./ConversationEditor";
import { ExecutionCard } from "./ExecutionCard";
import { TaskCode } from "./TaskCode";
import { TaskDeleteDialog, TaskRestoreButton } from "./TaskDeleteDialog";
import { AgentHistoryDialog } from "../agents/AgentHistory";
import { ParticipantSidebar } from "./ParticipantSidebar";
import { TaskNavigation } from "../projects/TaskNavigation";
import { MembersDialog } from "./MembersDialog";
import type {
  Conversation,
  Message,
  Reference,
  Participant,
  TaskLocation,
} from "./types";

export function ConversationPane({
  id,
  agents,
  conversations,
  quote,
  onQuoteUsed,
  onChanged,
  onBranch,
  onOpenRun,
  onOpenTask,
  focus,
  onRestored,
}: {
  id: string;
  agents: Agent[];
  conversations: Conversation[];
  quote?: Reference;
  onQuoteUsed: () => void;
  onChanged: () => void;
  onBranch: (message: Message) => void;
  onOpenRun: (id: string) => void;
  onOpenTask: (location: TaskLocation) => void;
  focus?: TaskLocation;
  onRestored: () => void;
}) {
  const detail = useConversation(id);
  const notes = useQuery<ReviewNote[]>("/conversations/" + id + "/notes");
  const operations = useQuery<Operation[]>(
    "/permissions/operations?conversation_id=" + id,
    0,
  );
  const [participantOpen, setParticipantOpen] = useState(
    () =>
      window.matchMedia("(min-width: 1280px)").matches &&
      localStorage.getItem("workbench-participants") !== "closed",
  );
  const [participantDrawer, setParticipantDrawer] = useState(
    () => !window.matchMedia("(min-width: 1280px)").matches,
  );
  useEffect(() => {
    const media = window.matchMedia("(min-width: 1280px)");
    const changed = () => {
      setParticipantDrawer(!media.matches);
      setParticipantOpen(
        media.matches &&
          localStorage.getItem("workbench-participants") !== "closed",
      );
    };
    media.addEventListener("change", changed);
    return () => media.removeEventListener("change", changed);
  }, []);
  const toggleParticipants = (open: boolean) => {
    setParticipantOpen(open);
    if (!participantDrawer)
      localStorage.setItem("workbench-participants", open ? "open" : "closed");
  };
  useEffect(() => {
    notes.refresh();
    operations.refresh();
  }, [detail.metadataRevision]);
  const [artifactsOpen, setArtifactsOpen] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [members, setMembers] = useState(false);
  const [editing, setEditing] = useState(false);
  const [quoted, setQuoted] = useState<Reference>();
  const [initialText, setInitialText] = useState<string>();
  const [older, setOlder] = useState<Message[]>([]);
  const [more, setMore] = useState<boolean>();
  const [error, setError] = useState<string>();
  const [audit, setAudit] = useState<string>();
  const [deleting, setDeleting] = useState(false);
  const [historyMember, setHistoryMember] = useState<Participant>();
  const focused = useRef<TaskLocation | undefined>(undefined);
  useEffect(() => {
    if (
      !focus ||
      focus.conversation_id !== id ||
      focused.current === focus ||
      !detail.data
    )
      return;
    focused.current = focus;
    if (!focus.step_id) return;
    const target = document.querySelector<HTMLElement>(
      '[data-step-id="' + CSS.escape(focus.step_id) + '"]',
    );
    if (target) {
      atBottom.current = false;
      target.scrollIntoView({ behavior: "smooth", block: "center" });
      target.classList.add("artifact-highlight");
      window.setTimeout(
        () => target.classList.remove("artifact-highlight"),
        1800,
      );
    } else if (focus.run_id) setAudit(focus.run_id);
  }, [focus, id, detail.data]);
  const [unseen, setUnseen] = useState(false);
  const scroll = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const restoredScroll = useRef(false);
  const count = (detail.data?.messages.length ?? 0) + older.length;
  const streamSequence = detail.data?.stream_drafts
    ?.map((d) => d.attempt_id + ":" + d.sequence)
    .join(",");
  useEffect(() => {
    if (!restoredScroll.current && detail.data && scroll.current) {
      restoredScroll.current = true;
      const saved = sessionStorage.getItem("workbench-scroll-" + id);
      if (saved !== null && Number(saved) > 0) {
        atBottom.current = false;
        scroll.current.scrollTop = Number(saved);
        return;
      }
    }
    if (atBottom.current)
      scroll.current?.scrollTo({
        top: scroll.current.scrollHeight,
        behavior: "smooth",
      });
    else setUnseen(true);
  }, [count, streamSequence]);
  const clearQuote = useCallback(() => {
    setQuoted(undefined);
    onQuoteUsed();
  }, [onQuoteUsed]);
  const clearInitial = useCallback(() => setInitialText(undefined), []);
  const value = detail.data;
  const changeArchive = async () => {
    if (!value) return;
    try {
      await patch("/conversations/" + id, {
        title: value.title,
        description: value.description,
        parent_issue_id: value.parent_issue_id,
        expected_revision: value.revision,
        archived: !value.archived,
      });
      detail.refresh();
      onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    }
  };
  const loadMore = async () => {
    const first = older[0] ?? value?.messages[0];
    if (!first) return;
    try {
      const page = await request<{ messages: Message[]; has_more: boolean }>(
        "/conversations/" + id + "/messages?before=" + first.id,
      );
      setOlder((previous) => [...page.messages, ...previous]);
      setMore(page.has_more);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "加载失败");
    }
  };
  if (!value)
    return (
      <>
        <ErrorNote message={detail.error} />
        <Loading />
      </>
    );
  const allMessages = [
    ...older.filter((m) => !value.messages.some((x) => x.id === m.id)),
    ...value.messages,
  ];
  return (
    <CapabilityOperationProvider
      key={id}
      messageIds={allMessages.map((message) => message.id)}
      runs={value.executions.flatMap((execution) =>
        execution.run_id
          ? [
              {
                id: execution.run_id,
                active: [
                  "queued",
                  "waiting_dependencies",
                  "running",
                  "pause_requested",
                  "paused",
                ].includes(execution.status),
                revision: JSON.stringify([
                  execution.status,
                  execution.used_calls,
                  execution.superseded_by,
                  execution.steps.map((step) => [
                    step.status,
                    step.attempt_count,
                    step.artifact_id,
                  ]),
                ]),
              },
            ]
          : [],
      )}
    >
      <div className="conversation-room">
        <section className="conversation-pane">
          {value.kind === "workspace" && (
            <TaskNavigation
              task={value}
              onOpenTask={onOpenTask}
              onChanged={() => {
                detail.refresh();
                onChanged();
              }}
            />
          )}
          <header className="conversation-heading">
            <div>
              <h1>{value.title}</h1>
              <span>
                {value.kind === "private" ? (
                  "私聊"
                ) : (
                  <TaskCode code={value.task_code} />
                )}
                {value.deleted_at
                  ? " · 已删除"
                  : value.archived
                    ? " · 已归档"
                    : ""}
              </span>
            </div>
            <div className="conversation-actions">
              {value.kind === "workspace" && !value.deleted_at && (
                <button
                  className="button ghost"
                  onClick={() => setMemoryOpen(true)}
                >
                  记忆
                </button>
              )}
              <button
                className="button ghost"

                onClick={() => setArtifactsOpen(true)}
              >
                当前成果
              </button>
              {value.kind === "workspace" && (
                <button
                  className="icon-button"
                  aria-label="任务成员状态"
                  aria-expanded={participantOpen}
                  title="任务成员状态"
                  onClick={() => toggleParticipants(!participantOpen)}
                >
                  <PanelRight size={17} />
                </button>
              )}
              <button
                className="button ghost"
                disabled={!!value.deleted_at || !!value.project_workflow}
                onClick={() => setMembers(true)}
              >
                <Users size={15} />
                成员 {value.members.length}
              </button>
              <button
                className="icon-button"
                disabled={!!value.deleted_at || !!value.project_workflow}
                aria-label="编辑会话"
                title="编辑"
                onClick={() => setEditing(true)}
              >
                <Settings2 size={17} />
              </button>
              <button
                className="icon-button"
                disabled={!!value.deleted_at || !!value.project_workflow}
                aria-label={value.archived ? "恢复会话" : "归档会话"}
                title={value.archived ? "恢复" : "归档"}
                onClick={() => void changeArchive()}
              >
                <Archive size={17} />
              </button>
              {value.kind === "workspace" && !value.deleted_at && (
                <button
                  className="icon-button danger-text"
                  aria-label="删除任务"
                  disabled={!!value.project_workflow}
                  title="删除任务"
                  onClick={() => setDeleting(true)}
                >
                  <Trash2 size={17} />
                </button>
              )}
            </div>
          </header>
          {value.deleted_at && (
            <div className="deleted-task-banner">
              <span>任务已删除 · 历史只读</span>
              <TaskRestoreButton
                task={value}
                onRestored={() => {
                  detail.refresh();
                  onRestored();
                }}
              />
            </div>
          )}
          {value.project_workflow && (
            <div className="deleted-task-banner">
              <span>任务正在由项目工作流执行</span>
              <button
                className="button"
                onClick={() => {
                  const link = value.project_workflow!;
                  window.dispatchEvent(
                    new CustomEvent("workbench-project-view", {
                      detail: {
                        projectId: value.project_id,
                        view: "workflows",
                        workflowId: link.workflow_id,
                        workflowRunId: link.run_id,
                      },
                    }),
                  );
                }}
              >
                打开工作流运行
              </button>
            </div>
          )}
          {value.kind === "workspace" &&
            !value.deleted_at &&
            !value.project_workflow && (
              <TaskControls
                task={value}
                agents={agents}
                onEdit={() => setEditing(true)}
                onChanged={() => {
                  detail.refresh();
                  onChanged();
                }}
              />
            )}
          {value.description && (
            <details className="task-description">
              <summary>
                {value.kind === "private" ? "会话说明" : "任务描述"}

                <button
                  onClick={(e) => {
                    e.preventDefault();
                    setInitialText(value.description);
                  }}
                  disabled={value.archived || !!value.deleted_at}
                >
                  放入输入框
                </button>
              </summary>
              {value.kind === "workspace" && <TaskPlanPreview task={value} />}
              <Markdown content={value.description} />
            </details>
          )}
          <ErrorNote message={detail.error || error} />
          <div
            ref={scroll}
            className="message-stream"
            onScroll={() => {
              const el = scroll.current!;
              atBottom.current =
                el.scrollHeight - el.scrollTop - el.clientHeight < 100;
              try {
                sessionStorage.setItem(
                  "workbench-scroll-" + id,
                  String(el.scrollTop),
                );
              } catch {
                /* Reading position is optional when storage is unavailable. */
              }
              if (atBottom.current) setUnseen(false);
            }}
          >
            {(more ?? value.has_more) && (
              <button className="older-button" onClick={() => void loadMore()}>
                加载较早消息
              </button>
            )}
            {value.legacy_workflow_ids.length > 0 && (
              <details className="legacy-links">
                <summary>
                  已有运行记录（{value.legacy_workflow_ids.length}）
                </summary>
                {value.legacy_workflow_ids.map((wid, i) => (
                  <button key={wid} onClick={() => onOpenRun(wid)}>
                    查看记录 {i + 1}
                  </button>
                ))}
              </details>
            )}
            {!allMessages.length && (
              <div className="conversation-empty">
                <p>
                  {value.kind === "private"
                    ? "开始对话"
                    : value.stage === "running"
                      ? "执行中"
                      : "准备好后开始运行"}
                </p>
                {value.members.length ? (
                  <small>{value.members.map((m) => m.alias).join("、")}</small>
                ) : (
                  <button
                    disabled={!!value.deleted_at}
                    className="button secondary"
                    onClick={() => setMembers(true)}
                  >
                    添加成员
                  </button>
                )}
              </div>
            )}
            {value.executions
              .filter(
                (e) =>
                  e.status !== "draft" &&
                  !allMessages.some((m) => m.id === e.source_message_id) &&
                  e.steps.length > 0,
              )
              .map((execution) => (
                <ExecutionCard
                  key={execution.id}
                  execution={execution}
                  conversationId={value.id}
                  ownerAgentId={
                    value.owner_agent_id ?? value.members[0]?.agent_id
                  }
                  showNavigation={
                    value.executions.find(
                      (item) => item.run_id === execution.run_id,
                    )?.id === execution.id
                  }
                  taskStage={
                    value.kind === "workspace" ? value.stage : undefined
                  }
                  operations={(operations.data ?? []).filter(
                    (op) => op.run_id === execution.run_id,
                  )}
                  onChanged={() => {
                    detail.refresh();
                    operations.refresh();
                  }}
                />
              ))}
            {allMessages.map((message) => {
              const execution = value.executions.find(
                (e) =>
                  e.source_message_id === message.id &&
                  (e.steps.length || e.status === "draft"),
              );
              const replyExecution = value.executions.find((e) =>
                e.steps.some((s) => s.id === message.step_id),
              );
              return (
                <div
                  key={message.id}
                  data-message-id={message.id}
                  data-step-id={message.step_id ?? undefined}
                  id={
                    message.artifact_id
                      ? "artifact-" + message.artifact_id
                      : undefined
                  }
                  className={
                    "message-block " +
                    (message.role === "user" ? "from-user" : "from-agent")
                  }
                >
                  <article className="message" data-testid="message">
                    <div className="message-author">
                      <span className="message-avatar">
                        {message.author_name.slice(0, 1)}
                      </span>
                      <strong>{message.author_name}</strong>
                      <time>
                        <DateText value={message.created_at} />
                      </time>
                    </div>
                    <div className="message-bubble">
                      {message.references.length > 0 && (
                        <div className="message-reference-labels">
                          {message.references.map((r) => (
                            <span key={r.id}>
                              引用 ·{" "}
                              {r.author ||
                                r.name ||
                                r.title ||
                                r.id.slice(0, 8)}
                            </span>
                          ))}
                        </div>
                      )}
                      {replyExecution?.invalidated_step_keys.includes(
                        replyExecution.steps.find(
                          (s) => s.id === message.step_id,
                        )?.key ?? "",
                      ) && (
                        <small className="draft-label">
                          历史成果 · 此分支已有后续版本
                        </small>
                      )}
                      <MessageBody
                        task={value}
                        message={message}
                        agents={agents}
                        notes={(notes.data ?? []).filter(
                          (n) => n.source_message_id === message.id,
                        )}
                        onChanged={() => {
                          detail.refresh();
                          notes.refresh();
                        }}
                      />
                      {message.role === "assistant" && (
                        <MessageNavigation messageId={message.id} />
                      )}
                      {execution?.status === "draft" && (
                        <small className="draft-label">待启动</small>
                      )}
                    </div>
                    <div className="message-tools">
                      <button
                        disabled={!!value.deleted_at}
                        title="引用"
                        onClick={() =>
                          setQuoted({
                            id: message.id,
                            kind: "message",
                            author: message.author_name,
                            content: message.content,
                            conversation_id: id,
                          })
                        }
                      >
                        <Quote size={13} />
                        引用
                      </button>
                      {value.kind === "workspace" && !value.deleted_at && (
                        <button onClick={() => onBranch(message)}>
                          <GitBranch size={13} />
                          建立分支
                        </button>
                      )}
                      {message.artifact_id && (
                        <button
                          onClick={() =>
                            void downloadArtifact(message.artifact_id!).catch(
                              (cause) =>
                                setError(
                                  cause instanceof Error
                                    ? cause.message
                                    : "下载失败",
                                ),
                            )
                          }
                        >
                          <Download size={13} />
                          下载
                        </button>
                      )}
                      {replyExecution?.run_id && (
                        <button
                          onClick={() => setAudit(replyExecution.run_id!)}
                        >
                          输入与运行
                        </button>
                      )}
                    </div>
                  </article>
                  {execution && execution.status !== "draft" && (
                    <ExecutionCard
                      execution={execution}
                      conversationId={value.id}
                      ownerAgentId={
                        value.owner_agent_id ?? value.members[0]?.agent_id
                      }
                      showNavigation={
                        value.executions.find(
                          (item) => item.run_id === execution.run_id,
                        )?.id === execution.id
                      }
                      taskStage={
                        value.kind === "workspace" ? value.stage : undefined
                      }
                      operations={(operations.data ?? []).filter(
                        (op) =>
                          op.run_id === execution.run_id &&
                          op.tool_name === "workbench_change_agents",
                      )}
                      onChanged={() => {
                        detail.refresh();
                        operations.refresh();
                      }}
                    />
                  )}
                </div>
              );
            })}
            <StreamMessages drafts={value.stream_drafts ?? []} />
          </div>
          {unseen && (
            <button
              className="unseen-button"
              onClick={() => {
                scroll.current?.scrollTo({
                  top: scroll.current.scrollHeight,
                  behavior: "smooth",
                });
                setUnseen(false);
              }}
            >
              查看新消息 ↓
            </button>
          )}
          {!value.deleted_at && !value.project_workflow && (
            <>
              {value.kind === "private" && (
                <DiagnosticPanel conversationId={id} />
              )}
              <Composer
                onConfigureResearch={() => setEditing(true)}
                conversation={value}
                agents={agents}
                quote={quoted ?? quote}
                onQuoteUsed={clearQuote}
                initialText={initialText}
                onInitialUsed={clearInitial}
                onSent={() => {
                  atBottom.current = true;
                  detail.refresh();
                }}
              />
            </>
          )}
          {artifactsOpen && (
            <TaskArtifacts
              task={value}
              conversations={conversations}
              agents={agents}
              onClose={() => setArtifactsOpen(false)}
              onChanged={onChanged}
              onOpenTask={(conversationId) => {
                setArtifactsOpen(false);
                onOpenTask({
                  conversation_id: conversationId,
                  kind: "workspace",
                });
              }}
              onQuote={
                value.archived || value.deleted_at || value.project_workflow
                  ? undefined
                  : (reference) => {
                      setArtifactsOpen(false);
                      setQuoted(reference);
                    }
              }
            />
          )}
          {memoryOpen && (
            <MemoryDrawer id={id} onClose={() => setMemoryOpen(false)} />
          )}
          {members && (
            <MembersDialog
              conversation={value}
              agents={agents}
              onClose={() => setMembers(false)}
              onChanged={async () => {
                await detail.refreshNow();
                onChanged();
              }}
            />
          )}
          {editing && (
            <ConversationEditor
              kind={value.kind}
              agents={agents}
              conversations={conversations}
              editing={value}
              onClose={() => setEditing(false)}
              onSaved={async () => {
                await detail.refreshNow();
                setEditing(false);
                onChanged();
              }}
            />
          )}
          {audit && (
            <ContextModal runId={audit} onClose={() => setAudit(undefined)} />
          )}
          {deleting && (
            <TaskDeleteDialog
              task={value}
              onClose={() => setDeleting(false)}
              onDeleted={() => {
                setDeleting(false);
                detail.refresh();
                onChanged();
              }}
            />
          )}
          {historyMember && (
            <AgentHistoryDialog
              agentId={historyMember.agent_id}
              name={historyMember.name}
              onClose={() => setHistoryMember(undefined)}
              onOpenTask={onOpenTask}
              onOpenRun={onOpenRun}
            />
          )}
        </section>
        {value.kind === "workspace" && (
          <ParticipantSidebar
            task={value}
            open={participantOpen}
            drawer={participantDrawer}
            onClose={() => toggleParticipants(false)}
            onChanged={() => {
              detail.refresh();
              onChanged();
            }}
            onOpenRun={(runId) => {
              if (participantDrawer) setParticipantOpen(false);
              setAudit(runId);
            }}
            onOpenTask={onOpenTask}
            onOpenAgent={setHistoryMember}
            onArtifacts={() => setArtifactsOpen(true)}
          />
        )}
      </div>
    </CapabilityOperationProvider>
  );
}
