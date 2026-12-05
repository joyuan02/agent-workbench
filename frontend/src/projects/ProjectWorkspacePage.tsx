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
  ArrowLeft,
  Columns3,
  FlaskConical,
  FolderPlus,
  List,
  PanelLeft,
  Plus,
  Search,
  Settings2,
  X,
  Layers,
  Folder,
  Workflow,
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
import { ProjectWorkflows } from "./workflows/ProjectWorkflows";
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
  const [projectId, setProjectId] = useState(
    () =>
      new URLSearchParams(location.search).get("workflow_project") ||
      saved("workbench-project", "all"),
  );
  const [view, setView] = useState<
    "board" | "list" | "task" | "experiments" | "workflows"
  >(() => {
    if (new URLSearchParams(location.search).has("workflow_project"))
      return "workflows";
    const previous = saved(
      "workbench-workspace-view",
      selectedId ? "task" : "board",
    );
    return (
      ["board", "list", "experiments", "workflows"].includes(previous) ||
      (previous === "task" && selectedId)
        ? previous
        : "board"
    ) as "board" | "list" | "task" | "experiments" | "workflows";
  });
  const [navCollapsed, setNavCollapsed] = useState(
    () => saved("workbench-project-sidebar", "open") === "closed",
  );
  const [experimentCreate, setExperimentCreate] = useState(0);
  const [workflowParent, setWorkflowParent] = useState<string>();
  const [experimentReady, setExperimentReady] = useState(false);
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
    view === "board" || view === "experiments" || view === "workflows"
      ? null
      : "/task-search?" + parameters.toString(),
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
      sessionStorage.setItem(
        "workbench-project-sidebar",
        navCollapsed ? "closed" : "open",
      );
      sessionStorage.setItem("workbench-project", projectId);
      sessionStorage.setItem("workbench-workspace-view", view);
    } catch {
      /* In-memory navigation remains available. */
    }
    if (view !== "workflows") {
      const url = new URL(location.href);
      if (url.searchParams.has("workflow_project")) {
        for (const key of ["workflow_project", "workflow", "workflow_run"])
          url.searchParams.delete(key);
        history.replaceState(history.state, "", url);
      }
    }
  }, [projectId, view, navCollapsed]);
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
      setView(
        d.view === "experiments"
          ? "experiments"
          : d.view === "workflows"
            ? "workflows"
            : "board",
      );
      setWorkflowParent(d.parentConversationId);
      if (d.workflowId && d.workflowRunId) {
        const url = new URL(location.href);
        url.searchParams.set("workflow_project", d.projectId);
        url.searchParams.set("workflow", d.workflowId);
        url.searchParams.set("workflow_run", d.workflowRunId);
        history.replaceState(history.state, "", url);
      }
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
    const refreshProject = (e: Event) => {
      const moved = (e as CustomEvent).detail;
      if (moved && moved.movedConversationId === selectedId) {
        setProjectId(moved.projectId ?? "unassigned");
      }
      refresh();
    };
    window.addEventListener("workbench-project-view", projectView);
    window.addEventListener("workbench-create-child", child);
    window.addEventListener("workbench-project-refresh", refreshProject);
    window.addEventListener("workbench-experiment", experiment);
    return () => {
      window.removeEventListener("workbench-project-view", projectView);
      window.removeEventListener("workbench-create-child", child);
      window.removeEventListener("workbench-project-refresh", refreshProject);
      window.removeEventListener("workbench-experiment", experiment);
    };
  }, [refresh, selectedId]);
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
  const chooseProject = (identity: string) => {
    setProjectId(identity);
    setAllSearch(false);
    setOffset(0);
    if (view !== "experiments") setView("board");
    closeList();
  };
  const boardParameters = new URLSearchParams(parameters);
  boardParameters.set("offset", "0");
  const filterCount =
    Number(!!stage) +
    Number(!!owner) +
    Number(!!executionStatus) +
    Number(filter !== "active") +
    Number(allSearch);
  const projectLinks = (
    <nav className="project-links" aria-label="项目">
      {[
        {
          id: "all",
          title: "全部项目",
          task_count: undefined,
          archived: false,
        },
        {
          id: "unassigned",
          title: "未归类",
          task_count: undefined,
          archived: false,
        },
        ...(projects.data ?? []),
      ].map((p) => (
        <button
          key={p.id}
          data-project-id={p.id}
          aria-current={projectId === p.id ? "page" : undefined}
          title={p.title}
          className={projectId === p.id ? "active" : ""}
          onClick={() => chooseProject(p.id)}
        >
          <span className="project-nav-symbol" aria-hidden="true">
            {p.id === "all" ? <Layers size={16} /> : <Folder size={16} />}
          </span>
          <span>
            {p.title}
            {p.archived ? " · 已归档" : ""}
          </span>
          {p.task_count !== undefined && <small>{p.task_count}</small>}
        </button>
      ))}
    </nav>
  );
  const taskRows = (
    <>
      {selected.size > 0 && (
        <div className="task-bulk-toolbar">
          <span>已选 {selected.size} 项</span>
          <button onClick={() => setMoving(true)}>归入项目</button>
          <button onClick={() => setSelected(new Set())}>清空</button>
        </div>
      )}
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
        {tasks.loading && !rows.length && (
          <p className="quiet-empty">正在读取任务…</p>
        )}
      </div>
      {tasks.data && (
        <div className="project-pagination">
          {(tasks.data.total > 60 || offset > 0) && (
            <button
              disabled={offset === 0}
              onClick={() => setOffset((o) => Math.max(0, o - 60))}
            >
              上一页
            </button>
          )}
          <small>
            {tasks.data.total > 60 && rows.length > 0
              ? `${offset + 1}–${offset + rows.length} / ${tasks.data.total} 项`
              : `${tasks.data.total} 项任务`}
          </small>
          {(tasks.data.total > 60 || offset > 0) && (
            <button
              disabled={offset + 60 >= tasks.data.total}
              onClick={() => setOffset((o) => o + 60)}
            >
              下一页
            </button>
          )}
        </div>
      )}
    </>
  );
  const searchField = (
    <label className="list-search">
      <Search size={15} />
      <input
        aria-label="搜索任务"
        placeholder="搜索任务或 MAC 编号"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
    </label>
  );
  return (
    <div
      className={
        "workspace-layout project-workbench" +
        (listOpen ? " list-open" : "") +
        (navCollapsed ? " side-collapsed" : "")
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
          <h2>{view === "task" ? "任务" : "项目"}</h2>
          <button
            className="icon-button"
            aria-label="新建项目"
            title="新建项目"
            onClick={() => setProjectEditor("new")}
          >
            <FolderPlus size={18} />
          </button>
          {view === "task" && (
            <button
              className="icon-button"
              aria-label="新建任务"
              onClick={newTask}
            >
              <Plus size={18} />
            </button>
          )}
        </div>
        {view === "task" ? (
          <>
            <details className="project-switcher">
              <summary>切换项目</summary>
              {projectLinks}
            </details>
            {searchField}
            <button
              className="board-entry"
              onClick={() => {
                setView("board");
                closeList();
              }}
            >
              <ArrowLeft size={14} />
              返回任务看板
            </button>
            {taskRows}
          </>
        ) : (
          projectLinks
        )}
        <ErrorNote
          message={
            projects.error || (view === "task" ? tasks.error : undefined)
          }
        />
      </aside>
      <div className={"project-main" + (view === "task" ? " task-open" : "")}>
        {view === "task" && (
          <button
            className="icon-button project-task-toggle"
            aria-label={navCollapsed ? "展开项目导航" : "收起项目导航"}
            onClick={() => setNavCollapsed((v) => !v)}
          >
            <PanelLeft size={18} />
          </button>
        )}
        {view !== "task" && (
          <>
            <header className="project-overview-heading">
              <button
                className="icon-button project-nav-toggle"
                aria-label={navCollapsed ? "展开项目导航" : "收起项目导航"}
                onClick={() => setNavCollapsed((v) => !v)}
              >
                <PanelLeft size={18} />
              </button>
              <div className="project-heading-title">
                {allSearch && query && <small>跨项目搜索</small>}
                <h1>
                  {chosen?.title ??
                    (projectId === "unassigned" ? "未归类任务" : "全部项目")}
                </h1>
                {chosen?.archived && (
                  <span className="quiet-tag">项目已归档</span>
                )}
              </div>
              {chosen && (
                <button
                  className="icon-button"
                  aria-label="编辑项目"
                  onClick={() => setProjectEditor(chosen)}
                >
                  <Settings2 size={16} />
                </button>
              )}
              {view !== "workflows" && (
                <button
                  className="button primary project-create"
                  disabled={
                    (view === "experiments" && !experimentReady) ||
                    (view !== "experiments" && !!chosen?.archived)
                  }
                  onClick={
                    view === "experiments"
                      ? () => setExperimentCreate((v) => v + 1)
                      : newTask
                  }
                >
                  <Plus size={16} />
                  {view === "experiments" ? "新建实验" : "新建任务"}
                </button>
              )}
            </header>
            <div className="project-toolbar">
              <nav className="project-view-tabs" aria-label="项目视图">
                {(
                  [
                    ["board", "看板", Columns3],
                    ["list", "列表", List],
                    ["experiments", "场景实验", FlaskConical],
                    ["workflows", "工作流", Workflow],
                  ] as const
                )
                  .filter(([id]) => id !== "workflows" || chosen)
                  .map(([id, label, Icon]) => (
                    <button
                      key={id}
                      className={view === id ? "active" : ""}
                      aria-pressed={view === id}
                      onClick={() => {
                        setView(id);
                        closeList();
                      }}
                    >
                      <Icon size={15} aria-hidden="true" />
                      {label}
                    </button>
                  ))}
              </nav>
              {view !== "experiments" && view !== "workflows" && searchField}
              {view !== "experiments" && view !== "workflows" && (
                <details
                  className="project-filter-options"
                  onKeyDown={(e) => {
                    if (e.key === "Escape") {
                      e.currentTarget.open = false;
                      e.currentTarget.querySelector("summary")?.focus();
                      e.stopPropagation();
                    }
                  }}
                >
                  <summary>
                    筛选{filterCount ? ` (${filterCount})` : ""}
                  </summary>
                  <div className="project-filter-fields">
                    <label>
                      任务范围
                      <select
                        aria-label="任务范围"
                        value={filter}
                        onChange={(e) =>
                          setFilter(e.target.value as typeof filter)
                        }
                      >
                        <option value="active">当前任务</option>
                        <option value="archived">已归档</option>
                        <option value="deleted">已删除</option>
                      </select>
                    </label>
                    <label>
                      阶段
                      <select
                        aria-label="按阶段筛选"
                        value={stage}
                        onChange={(e) => setStage(e.target.value)}
                      >
                        <option value="">全部阶段</option>
                        <option value="prepare">准备</option>
                        <option value="running">运行中</option>
                        <option value="review">人工审查</option>
                        <option value="completed">已完成</option>
                      </select>
                    </label>
                    <label>
                      负责人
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
                    </label>
                    <label>
                      执行状态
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
                    </label>
                    <label className="check-row">
                      <input
                        type="checkbox"
                        checked={allSearch}
                        onChange={(e) => setAllSearch(e.target.checked)}
                      />
                      在全部项目中搜索
                    </label>
                    <label className="check-row">
                      <input
                        type="checkbox"
                        checked={tree}
                        onChange={(e) => setTree(e.target.checked)}
                      />
                      按父子层级显示
                    </label>
                    {filterCount > 0 && (
                      <button
                        className="button secondary"
                        onClick={() => {
                          setStage("");
                          setOwner("");
                          setExecutionStatus("");
                          setFilter("active");
                          setAllSearch(false);
                        }}
                      >
                        清除筛选
                      </button>
                    )}
                  </div>
                </details>
              )}
            </div>
          </>
        )}
        {view === "task" && selectedId ? (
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
          <div className="project-canvas">
            {view === "workflows" ? (
              chosen ? (
                <ProjectWorkflows
                  key={`${chosen.id}/${workflowParent || ""}`}
                  projectId={chosen.id}
                  agents={agents}
                  openTask={open}
                  parentHint={workflowParent}
                />
              ) : (
                <p>选择具体项目后使用工作流。</p>
              )
            ) : view === "experiments" ? (
              <ExperimentCenterPage
                projectId={projectId}
                onOpenTask={onOpenTask}
                focus={experimentFocus}
                embedded
                createRequest={experimentCreate}
                onReady={setExperimentReady}
              />
            ) : (
              <>
                <ErrorNote message={tasks.error} />
                {chosen?.background && (
                  <details className="project-overview-background">
                    <summary>项目背景 · v{chosen.revision}</summary>
                    <Markdown content={chosen.background} />
                  </details>
                )}
                {view === "list" ? (
                  <section className="project-task-list" aria-label="任务列表">
                    {taskRows}
                  </section>
                ) : (
                  <TaskBoard
                    key={boardParameters.toString()}
                    compact
                    query={boardParameters.toString()}
                    tasks={[]}
                    allTasks={[]}
                    agents={agents}
                    onChanged={refresh}
                    onDelete={setDeleting}
                    onCreate={newTask}
                    onOpen={open}
                    readOnly={filter !== "active"}
                  />
                )}
              </>
            )}
          </div>
        )}
      </div>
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
