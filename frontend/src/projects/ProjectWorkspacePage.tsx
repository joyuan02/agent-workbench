import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  ChevronDown,
  ChevronRight,
  FlaskConical,
  FolderPlus,
  PanelLeft,
  Plus,
  Search,
  Settings2,
  X,
} from "lucide-react";
import { useQuery } from "../hooks";
import { ErrorNote, Markdown } from "../components/ui";
import { ConversationEditor } from "../conversations/ConversationEditor";
import { ConversationPane } from "../conversations/ConversationPane";
import { TaskBoard } from "../conversations/TaskBoard";
import { TaskListItem } from "../conversations/TaskListItem";
import { TaskDeleteDialog } from "../conversations/TaskDeleteDialog";
import type { Conversation, Message, Reference } from "../conversations/types";
import type { WorkspaceProps } from "../pages/WorkspacePage";
import { ExperimentCenterPage } from "../experiments/ExperimentCenterPage";
import { ProjectEditor, ProjectMoveDialog } from "./ProjectEditor";
import type { Project, SearchPage } from "./types";

function saved(key: string, fallback: string) {
  try {
    return sessionStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}
export function ProjectWorkspacePage({
  agents,
  selectedId,
  onSelect,
  onOpenRun,
  onOpenTask,
  focus,
  requestedView,
}: WorkspaceProps) {
  const [projectId, setProjectId] = useState(() =>
    saved("workbench-project", "all"),
  );
  const [view, setView] = useState<"board" | "task" | "experiments">(
    () =>
      saved("workbench-workspace-view", selectedId ? "task" : "board") as
        "board" | "task" | "experiments",
  );
  const [filter, setFilter] = useState<"active" | "archived" | "deleted">(
    "active",
  );
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [allSearch, setAllSearch] = useState(false);
  const [stage, setStage] = useState("");
  const [owner, setOwner] = useState("");
  const [executionStatus, setExecutionStatus] = useState("");
  const [offset, setOffset] = useState(0);
  useEffect(() => setSelected(new Set()), [offset]);
  const [tree, setTree] = useState(true);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [moving, setMoving] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const listToggle = useRef<HTMLButtonElement>(null);
  const [creating, setCreating] = useState(false);
  const [parentIssue, setParentIssue] = useState<string | null>(null);
  const [projectEditor, setProjectEditor] = useState<Project | "new">();
  const [deleting, setDeleting] = useState<Conversation>();
  const [branch, setBranch] = useState<Message>();
  const [quote, setQuote] = useState<Reference>();
  const [experimentFocus, setExperimentFocus] = useState<{
    kind: string;
    id: string;
  }>();
  const projects = useQuery<Project[]>("/projects", 5000);
  const chosen = projects.data?.find((p) => p.id === projectId);
  const selectedTask = useQuery<Conversation>(
    selectedId ? "/conversations/" + selectedId : null,
  );
  const effectiveProject = allSearch && query ? "all" : projectId;
  const parameters = new URLSearchParams({
    project_id: effectiveProject,
    q: query,
    archived: String(filter === "archived"),
    deleted: String(filter === "deleted"),
    offset: String(offset),
    limit: "60",
  });
  if (stage) parameters.set("stage", stage);
  if (owner) parameters.set("owner", owner);
  if (executionStatus) parameters.set("execution_status", executionStatus);
  const tasks = useQuery<SearchPage>(
    "/task-search?" + parameters.toString(),
    5000,
  );
  const rows = tasks.data?.items ?? [];
  const closeList = useCallback(() => {
    setListOpen(false);
    listToggle.current?.focus();
  }, []);
  const refresh = useCallback(() => {
    tasks.refresh();
    projects.refresh();
    selectedTask.refresh();
  }, [tasks.refresh, projects.refresh, selectedTask.refresh]);
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search), 180);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    setOffset(0);
    setSelected(new Set());
  }, [projectId, query, stage, owner, executionStatus, filter, allSearch]);
  useEffect(() => {
    try {
      sessionStorage.setItem("workbench-project", projectId);
      sessionStorage.setItem("workbench-workspace-view", view);
    } catch {
      /* In-memory navigation remains available. */
    }
  }, [projectId, view]);
  useEffect(() => {
    if (requestedView) setView(requestedView.view);
  }, [requestedView]);
  useEffect(() => {
    if (focus?.conversation_id === selectedId) setView("task");
  }, [focus, selectedId]);
  const previousSelected = useRef(selectedId);
  useEffect(() => {
    if (previousSelected.current !== selectedId) {
      previousSelected.current = selectedId;
      setView("task");
    }
  }, [selectedId]);
  useEffect(() => {
    const item = selectedTask.data;
    if (!item || view !== "task") return;
    setProjectId(item.project_id ?? "unassigned");
    setFilter(
      item.deleted_at ? "deleted" : item.archived ? "archived" : "active",
    );
  }, [selectedTask.data, view]);
  useEffect(() => {
    const projectView = (e: Event) => {
      const d = (e as CustomEvent).detail;
      setProjectId(d.projectId ?? "all");
      setView(d.view === "experiments" ? "experiments" : "board");
      setSearch("");
      setStage("");
    };
    const child = (e: Event) => {
      const d = (e as CustomEvent).detail;
      setProjectId(d.projectId ?? "unassigned");
      setParentIssue(d.parentIssueId);
      setCreating(true);
    };
    const experiment = (e: Event) => {
      const d = (e as CustomEvent).detail;
      setExperimentFocus({ kind: d.kind, id: d.id });
      setView("experiments");
    };
    window.addEventListener("workbench-project-view", projectView);
    window.addEventListener("workbench-create-child", child);
    window.addEventListener("workbench-project-refresh", refresh);
    window.addEventListener("workbench-experiment", experiment);
    return () => {
      window.removeEventListener("workbench-project-view", projectView);
      window.removeEventListener("workbench-create-child", child);
      window.removeEventListener("workbench-project-refresh", refresh);
      window.removeEventListener("workbench-experiment", experiment);
    };
  }, [refresh]);
  useEffect(() => {
    if (!listOpen) return;
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeList();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [listOpen, closeList]);
  const open = (id: string) => {
    setView("task");
    onSelect(id);
    setListOpen(false);
    setQuote(undefined);
  };
  const clearQuote = useCallback(() => setQuote(undefined), []);
  const newTask = () => {
    setParentIssue(null);
    setCreating(true);
  };
  const groupRows = rows.filter((r) => selected.has(r.id));
  const visited = new Set<string>();
  const renderRow = (item: Conversation, depth = 0): ReactNode => {
    if (visited.has(item.id)) return null;
    visited.add(item.id);
    const children = tree
      ? rows.filter((c) => c.parent_issue_id === item.issue_id)
      : [];
    return (
      <div key={item.id} className="task-tree-node">
        <div
          className="task-tree-row"
          style={{ paddingLeft: Math.min(depth, 5) * 12 }}
        >
          {!item.deleted_at && (
            <input
              type="checkbox"
              aria-label={`选择 ${item.task_code} ${item.title}`}
              checked={selected.has(item.id)}
              onChange={(e) =>
                setSelected((previous) => {
                  const next = new Set(previous);
                  if (e.target.checked) next.add(item.id);
                  else next.delete(item.id);
                  return next;
                })
              }
            />
          )}
          {tree && children.length > 0 ? (
            <button
              className="tree-toggle icon-button"
              aria-label={collapsed.has(item.id) ? "展开子任务" : "收起子任务"}
              onClick={() =>
                setCollapsed((previous) => {
                  const next = new Set(previous);
                  if (next.has(item.id)) next.delete(item.id);
                  else next.add(item.id);
                  return next;
                })
              }
            >
              {collapsed.has(item.id) ? (
                <ChevronRight size={13} />
              ) : (
                <ChevronDown size={13} />
              )}
            </button>
          ) : (
            <span className="tree-toggle-space" />
          )}
          <TaskListItem
            task={item}
            selected={selectedId === item.id && view === "task"}
            onOpen={() => open(item.id)}
            onDelete={() => setDeleting(item)}
          />
        </div>
        {!collapsed.has(item.id) &&
          children.map((c) => renderRow(c, depth + 1))}
      </div>
    );
  };
  const roots = tree
    ? rows.filter((c) => !rows.some((p) => p.issue_id === c.parent_issue_id))
    : rows;
  return (
    <div
      className={
        "workspace-layout project-workbench" + (listOpen ? " list-open" : "")
      }
    >
      <button
        ref={listToggle}
        className="workspace-list-toggle icon-button"
        aria-label={listOpen ? "收起会话列表" : "展开会话列表"}
        aria-expanded={listOpen}
        aria-controls="workspace-conversations"
        onClick={() => setListOpen((v) => !v)}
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
        id="workspace-conversations"
        className="conversation-list"
        aria-label="项目与任务列表"
      >
        <div className="list-heading">
          <h2>工作区</h2>
          <button
            className="icon-button"
            aria-label="新建项目"
            title="新建项目"
            onClick={() => setProjectEditor("new")}
          >
            <FolderPlus size={18} />
          </button>
          <button
            className="icon-button"
            aria-label="新建工作区"
            title="新建任务"
            onClick={newTask}
          >
            <Plus size={19} />
          </button>
        </div>
        <div className="project-selector-row">
          <select
            aria-label="筛选项目"
            value={projectId}
            onChange={(e) => {
              setProjectId(e.target.value);
              if (view !== "experiments") setView("board");
              setSearch("");
            }}
          >
            <option value="all">全部项目</option>
            <option value="unassigned">未归类</option>
            {projects.data?.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
                {p.archived ? " · 已归档" : ""}
              </option>
            ))}
          </select>
          {chosen && (
            <button
              className="icon-button"
              aria-label="编辑项目"
              title="编辑项目"
              onClick={() => setProjectEditor(chosen)}
            >
              <Settings2 size={16} />
            </button>
          )}
        </div>
        <div className="workspace-view-switch">
          <button
            className={view !== "experiments" ? "active" : ""}
            onClick={() => setView("board")}
          >
            任务
          </button>
          <button
            className={view === "experiments" ? "active" : ""}
            onClick={() => {
              setView("experiments");
              closeList();
            }}
          >
            <FlaskConical size={14} />
            场景实验
          </button>
        </div>
        <label className="list-search">
          <Search size={15} />
          <input
            aria-label="搜索会话"
            placeholder="搜索标题或 MAC 编号"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        {search && (
          <label className="check-row project-search-all">
            <input
              type="checkbox"
              checked={allSearch}
              onChange={(e) => setAllSearch(e.target.checked)}
            />
            在全部项目中搜索
          </label>
        )}
        <div className="list-filter">
          <button
            className={filter === "active" ? "active" : ""}
            onClick={() => setFilter("active")}
          >
            当前任务
          </button>
          <button
            className={filter === "archived" ? "active" : ""}
            onClick={() => setFilter("archived")}
          >
            已归档
          </button>
          <button
            className={filter === "deleted" ? "active" : ""}
            onClick={() => {
              setFilter("deleted");
            }}
          >
            已删除
          </button>
        </div>
        <details className="project-filter-options">
          <summary>筛选与显示</summary>
          <select
            aria-label="按阶段筛选"
            value={stage}
            onChange={(e) => setStage(e.target.value)}
          >
            <option value="">全部阶段</option>
            <option value="prepare">准备中</option>
            <option value="running">运行中</option>
            <option value="review">待审查</option>
            <option value="completed">已完成</option>
          </select>
          <select
            aria-label="筛选负责人"
            value={owner}
            onChange={(e) => setOwner(e.target.value)}
          >
            <option value="">全部负责人</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
          <select
            aria-label="筛选执行状态"
            value={executionStatus}
            onChange={(e) => setExecutionStatus(e.target.value)}
          >
            <option value="">全部执行状态</option>
            <option value="queued">排队中</option>
            <option value="running">运行中</option>
            <option value="paused">已暂停</option>
            <option value="failed">失败</option>
            <option value="cancelled">已取消</option>
            <option value="succeeded">本轮已结束</option>
          </select>
          <label className="check-row">
            <input
              type="checkbox"
              checked={tree}
              onChange={(e) => setTree(e.target.checked)}
            />
            按父子层级显示
          </label>
        </details>
        {selected.size > 0 && (
          <div className="task-bulk-toolbar">
            <span>已选 {selected.size} 项</span>
            <button onClick={() => setMoving(true)}>归入项目</button>
            <button onClick={() => setSelected(new Set())}>清空</button>
          </div>
        )}
        <button
          className={"board-entry " + (view === "board" ? "selected" : "")}
          onClick={() => {
            setView("board");
            closeList();
          }}
        >
          任务看板
        </button>
        <ErrorNote message={tasks.error ?? projects.error} />
        <div className="conversation-list-items task-tree">
          {query &&
            tasks.data?.ancestors
              .filter((a) => !rows.some((r) => r.id === a.id))
              .map((a) => (
                <button
                  className="search-ancestor"
                  key={a.id}
                  onClick={() => open(a.id)}
                >
                  父任务：{a.task_code} {a.title}
                </button>
              ))}
          {roots.map((r) => renderRow(r))}
          {!rows.length && !tasks.loading && (
            <p className="quiet-empty">当前筛选没有任务</p>
          )}
        </div>
        <div className="project-pagination">
          <button
            disabled={offset === 0}
            onClick={() => setOffset((o) => Math.max(0, o - 60))}
          >
            上一页
          </button>
          <small>
            {tasks.data?.total ?? 0} 项 · 本页 {rows.length}
          </small>
          <button
            disabled={offset + 60 >= (tasks.data?.total ?? 0)}
            onClick={() => setOffset((o) => o + 60)}
          >
            下一页
          </button>
        </div>
      </aside>
      {view === "experiments" ? (
        <div className="embedded-page">
          <ExperimentCenterPage
            projectId={projectId}
            onOpenTask={onOpenTask}
            focus={experimentFocus}
          />
        </div>
      ) : view === "task" && selectedId ? (
        <ConversationPane
          key={selectedId}
          id={selectedId}
          agents={agents}
          conversations={rows}
          quote={quote}
          onQuoteUsed={clearQuote}
          onChanged={refresh}
          onBranch={(message) => {
            setBranch(message);
            setParentIssue(selectedTask.data?.issue_id ?? null);
            setCreating(true);
          }}
          onOpenRun={onOpenRun}
          onOpenTask={onOpenTask}
          focus={focus}
          onRestored={() => {
            setFilter("active");
            refresh();
          }}
        />
      ) : (
        <div className="project-overview">
          <header className="project-overview-heading">
            <div>
              <h1>
                {chosen?.title ??
                  (projectId === "unassigned" ? "未归类任务" : "全部项目")}
              </h1>
              <p>
                {chosen
                  ? `${chosen.task_count} 个未归档任务`
                  : `当前筛选共 ${tasks.data?.total ?? 0} 项任务`}
                {chosen?.archived ? " · 项目已归档" : ""}
              </p>
            </div>
            <button
              className="button secondary"
              onClick={() => setView("experiments")}
            >
              查看场景实验
            </button>
          </header>
          {chosen?.background && (
            <details className="project-overview-background">
              <summary>项目背景 · v{chosen.revision}</summary>
              <Markdown content={chosen.background} />
            </details>
          )}
          <TaskBoard
            tasks={rows}
            allTasks={rows}
            agents={agents}
            onChanged={refresh}
            onDelete={setDeleting}
            onCreate={newTask}
            onOpen={open}
          />
          <small className="project-page-note">
            看板展示当前筛选的本页任务。父子关系、执行依赖和任务阶段分别管理。
          </small>
        </div>
      )}
      {projectEditor && (
        <ProjectEditor
          project={projectEditor === "new" ? undefined : projectEditor}
          onClose={() => setProjectEditor(undefined)}
          onSaved={(p) => {
            setProjectEditor(undefined);
            setProjectId(p.id);
            setView("board");
            projects.refresh();
          }}
        />
      )}
      {moving && (
        <ProjectMoveDialog
          tasks={groupRows}
          projects={projects.data ?? []}
          onClose={() => setMoving(false)}
          onSaved={() => {
            setMoving(false);
            setSelected(new Set());
            refresh();
          }}
        />
      )}
      {deleting && (
        <TaskDeleteDialog
          task={deleting}
          onClose={() => setDeleting(undefined)}
          onDeleted={() => {
            setDeleting(undefined);
            refresh();
          }}
        />
      )}
      {creating && (
        <ConversationEditor
          kind="workspace"
          agents={agents}
          conversations={rows}
          initialProjectId={
            projectId !== "all" && projectId !== "unassigned" ? projectId : null
          }
          initialParentIssueId={parentIssue}
          onClose={() => {
            setCreating(false);
            setBranch(undefined);
          }}
          onSaved={(item) => {
            setCreating(false);
            setView("task");
            setProjectId(item.project_id ?? "unassigned");
            onSelect(item.id);
            if (branch)
              setQuote({
                id: branch.id,
                kind: "message",
                author: branch.author_name,
                content: branch.content,
              });
            setBranch(undefined);
            refresh();
          }}
        />
      )}
    </div>
  );
}
