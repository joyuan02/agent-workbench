import { useCallback, useEffect, useRef, useState } from "react";
import { FlaskConical, Plus, Search, PanelLeft, X } from "lucide-react";
import { useQuery } from "../hooks";
import type { Agent } from "../types";
import { ErrorNote } from "../components/ui";
import { matchesTask } from "../conversations/TaskCode";
import { TaskListItem } from "../conversations/TaskListItem";
import { TaskDeleteDialog } from "../conversations/TaskDeleteDialog";
import { TaskBoard } from "../conversations/TaskBoard";
import { ConversationEditor } from "../conversations/ConversationEditor";
import { ConversationPane } from "../conversations/ConversationPane";
import type {
  Conversation,
  Message,
  Reference,
  TaskLocation,
} from "../conversations/types";
import { ExperimentsPage } from "./ExperimentsPage";
import { ProjectWorkspacePage } from "../projects/ProjectWorkspacePage";

export type WorkspaceProps = {
  kind: "workspace" | "private";
  agents: Agent[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onOpenRun: (id: string) => void;
  onOpenTask: (location: TaskLocation) => void;
  focus?: TaskLocation;
  requestedView?: { view: "experiments" | "board" | "task"; revision: number };
};

export function WorkspacePage(props: WorkspaceProps) {
  return props.kind === "workspace" ? (
    <ProjectWorkspacePage {...props} />
  ) : (
    <LegacyWorkspacePage {...props} />
  );
}

function LegacyWorkspacePage({
  kind,
  agents,
  selectedId,
  onSelect,
  onOpenRun,
  onOpenTask,
  focus,
}: {
  kind: "workspace" | "private";
  agents: Agent[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onOpenRun: (id: string) => void;
  onOpenTask: (location: TaskLocation) => void;
  focus?: TaskLocation;
}) {
  const [listOpen, setListOpen] = useState(false);
  const listToggle = useRef<HTMLButtonElement>(null);
  const closeList = useCallback(() => {
    setListOpen(false);
    listToggle.current?.focus();
  }, []);
  useEffect(() => {
    if (!listOpen) return;
    const dismiss = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeList();
    };
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [listOpen, closeList]);
  const [filter, setFilter] = useState<"active" | "archived" | "deleted">(
    "active",
  );
  const [deleting, setDeleting] = useState<Conversation>();
  const [board, setBoard] = useState(kind === "workspace" && !selectedId);
  const spaces = useQuery<Conversation[]>(
    "/conversations?kind=" +
      kind +
      "&archived=" +
      (filter === "archived") +
      "&deleted=" +
      (filter === "deleted"),
    5000,
  );
  useEffect(() => {
    if (focus?.conversation_id === selectedId) {
      setBoard(false);
      setExperiments(false);
    }
  }, [focus, selectedId]);
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const [experiments, setExperiments] = useState(false);
  const [quote, setQuote] = useState<Reference>();
  const [branch, setBranch] = useState<Message>();
  const clearQuote = useCallback(() => setQuote(undefined), []);
  const close = useCallback(() => {
    setCreating(false);
    setBranch(undefined);
  }, []);
  const saved = (item: Conversation) => {
    setBoard(false);
    setListOpen(false);
    onSelect(item.id);
    setCreating(false);
    setExperiments(false);
    if (branch)
      setQuote({
        id: branch.id,
        kind: "message",
        author: branch.author_name,
        content: branch.content,
      });
    setBranch(undefined);
    spaces.refresh();
  };
  return (
    <div className={"workspace-layout" + (listOpen ? " list-open" : "")}>
      <button
        ref={listToggle}
        className="workspace-list-toggle icon-button"
        aria-label={listOpen ? "收起会话列表" : "展开会话列表"}
        aria-expanded={listOpen}
        aria-controls={kind + "-conversations"}
        onClick={() => setListOpen((open) => !open)}
      >
        {listOpen ? <X size={19} /> : <PanelLeft size={19} />}
      </button>
      {listOpen && (
        <button
          className="workspace-list-backdrop"
          aria-label="关闭会话列表"
          tabIndex={-1}
          onClick={closeList}
        />
      )}
      <aside
        id={kind + "-conversations"}
        className="conversation-list"
        aria-label="会话列表"
      >
        <div className="list-heading">
          <h2>{kind === "workspace" ? "工作区" : "私聊"}</h2>
          <button
            className="icon-button"
            aria-label={kind === "workspace" ? "新建工作区" : "新建私聊"}
            onClick={() => setCreating(true)}
          >
            <Plus size={19} />
          </button>
        </div>
        <label className="list-search">
          <Search size={15} />
          <input
            aria-label="搜索会话"
            placeholder="搜索"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        <div className="list-filter">
          <button
            className={filter === "active" ? "active" : ""}
            onClick={() => setFilter("active")}
          >
            进行中
          </button>
          <button
            className={filter === "archived" ? "active" : ""}
            onClick={() => setFilter("archived")}
          >
            已归档
          </button>
          {kind === "workspace" && (
            <button
              className={filter === "deleted" ? "active" : ""}
              onClick={() => {
                setFilter("deleted");
                setBoard(false);
              }}
            >
              已删除
            </button>
          )}
        </div>
        {kind === "workspace" && (
          <button
            className={"board-entry " + (board ? "selected" : "")}
            onClick={() => {
              closeList();
              setBoard(true);
              if (filter === "deleted") setFilter("active");
              setExperiments(false);
            }}
          >
            任务看板
          </button>
        )}
        <ErrorNote message={spaces.error} />
        <div className="conversation-list-items">
          {spaces.data
            ?.filter((c) => matchesTask(c, search))
            .map((c) => (
              <TaskListItem
                key={c.id}
                task={c}
                selected={selectedId === c.id && !experiments && !board}
                onDelete={() => setDeleting(c)}
                onOpen={() => {
                  closeList();
                  setBoard(false);
                  onSelect(c.id);
                  setExperiments(false);
                  setQuote(undefined);
                }}
              />
            ))}
        </div>
        {kind === "workspace" && (
          <button
            className={"experiments-entry " + (experiments ? "selected" : "")}
            onClick={() => {
              closeList();
              setExperiments((v) => !v);
            }}
          >
            <FlaskConical size={16} />
            场景实验
          </button>
        )}
      </aside>
      {experiments ? (
        <div className="embedded-page">
          <ExperimentsPage />
        </div>
      ) : board && kind === "workspace" ? (
        <TaskBoard
          tasks={(spaces.data ?? []).filter((c) => matchesTask(c, search))}
          allTasks={spaces.data ?? []}
          agents={agents}
          onChanged={spaces.refresh}
          onDelete={setDeleting}
          onCreate={() => setCreating(true)}
          onOpen={(id) => {
            setBoard(false);
            onSelect(id);
          }}
        />
      ) : selectedId ? (
        <ConversationPane
          key={selectedId}
          id={selectedId}
          agents={agents}
          conversations={spaces.data ?? []}
          quote={quote}
          onQuoteUsed={clearQuote}
          onChanged={spaces.refresh}
          onBranch={(message) => {
            setBranch(message);
            setCreating(true);
          }}
          onOpenRun={onOpenRun}
          onOpenTask={onOpenTask}
          focus={focus}
          onRestored={() => {
            setFilter("active");
            spaces.refresh();
          }}
        />
      ) : (
        <div className="workspace-placeholder">
          <p>{kind === "workspace" ? "选择或新建工作区" : "选择或新建私聊"}</p>
          <button
            className="button secondary"
            onClick={() => setCreating(true)}
          >
            <Plus size={16} />
            {kind === "workspace" ? "新建工作区" : "新建私聊"}
          </button>
        </div>
      )}
      {deleting && (
        <TaskDeleteDialog
          task={deleting}
          onClose={() => setDeleting(undefined)}
          onDeleted={() => {
            setDeleting(undefined);
            spaces.refresh();
          }}
        />
      )}
      {creating && (
        <ConversationEditor
          kind={kind}
          agents={agents}
          conversations={spaces.data ?? []}
          onClose={close}
          onSaved={saved}
        />
      )}
    </div>
  );
}
