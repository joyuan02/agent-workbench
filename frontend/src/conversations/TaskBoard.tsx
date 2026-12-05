import { Plus, GitBranch, Trash2 } from "lucide-react";
import { useItemActions } from "../components/ItemActions";
import { useState } from "react";
import type { Agent } from "../types";
import { ErrorNote, Status } from "../components/ui";
import type { Conversation, TaskStage } from "./types";
import { taskStages, useTaskStage } from "./taskStages";
import { useBoardData } from "./useBoardData";
import { TaskStageConfirmation } from "./TaskStageConfirmation";

export function TaskBoard({
  tasks: initialTasks,
  allTasks: initialAllTasks,
  agents,
  onOpen,
  onChanged,
  onCreate,
  onDelete,
  query,
  compact = false,
  readOnly = false,
}: {
  tasks: Conversation[];
  allTasks: Conversation[];
  agents: Agent[];
  onOpen: (id: string) => void;
  onChanged: () => void;
  onCreate: () => void;
  onDelete: (task: Conversation) => void;
  query?: string;
  compact?: boolean;
  readOnly?: boolean;
}) {
  const [revision, setRevision] = useState(0);
  const data = useBoardData(query, revision);
  const tasks = query === undefined ? initialTasks : data.items;
  const allTasks = query === undefined ? initialAllTasks : data.items;
  const control = useTaskStage(() => {
    setRevision((v) => v + 1);
    onChanged();
  });
  const [over, setOver] = useState<TaskStage>();
  const [dragging, setDragging] = useState<string>();
  return (
    <section className="task-board-pane" aria-label="任务看板">
      {!compact && (
        <header>
          <h1>任务</h1>
          <span className="board-total">{tasks.length}</span>
          <button className="button primary" onClick={onCreate}>
            <Plus size={15} />
            新建任务
          </button>
        </header>
      )}
      <ErrorNote message={control.error || data.error} />
      {query !== undefined && !data.counts && (
        <p className="quiet-empty">正在读取看板…</p>
      )}
      {control.busy && (
        <p className="board-feedback" role="status">
          正在更新任务阶段…
        </p>
      )}
      <div className="task-board">
        {taskStages.map((stage) => (
          <section
            key={stage.id}
            aria-label={stage.label}
            data-stage={stage.id}
            className={"task-column" + (over === stage.id ? " drag-over" : "")}
            onDragOver={(e) => {
              if (e.dataTransfer.types.includes("application/workbench-task")) {
                e.preventDefault();
                setOver(stage.id);
                const canvas = e.currentTarget.closest(".project-canvas");
                if (canvas) {
                  const bounds = canvas.getBoundingClientRect();
                  if (e.clientY > bounds.bottom - 64) canvas.scrollBy(0, 24);
                  else if (e.clientY < bounds.top + 64) canvas.scrollBy(0, -24);
                }
              }
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null))
                setOver(undefined);
            }}
            onDrop={(e) => {
              e.preventDefault();
              setOver(undefined);
              const task = tasks.find(
                (t) =>
                  t.id === e.dataTransfer.getData("application/workbench-task"),
              );
              setDragging(undefined);
              if (task && !readOnly && !task.archived && !task.deleted_at)
                void control.move(task, stage.id);
            }}
          >
            <h2>
              {stage.label}
              <small>
                {data.counts?.[stage.id] ??
                  tasks.filter((t) => t.stage === stage.id).length}
              </small>
            </h2>
            {dragging && over === stage.id && (
              <p className="board-drop-hint">
                {stage.id === "running"
                  ? "松开后开始或继续执行"
                  : stage.id === "completed"
                    ? "松开后标记完成；有执行时先确认"
                    : "松开后移入；执行中的任务将暂停"}
              </p>
            )}
            <div className="task-column-items">
              {tasks
                .filter((t) => t.stage === stage.id)
                .map((task) => (
                  <TaskCard
                    key={task.id}
                    task={task}
                    parent={
                      allTasks.find(
                        (item) => item.issue_id === task.parent_issue_id,
                      ) ??
                      data.ancestors.find(
                        (item) => item.issue_id === task.parent_issue_id,
                      )
                    }
                    agents={agents}
                    busy={!!control.busy}
                    onOpen={onOpen}
                    onMove={(stage) => void control.move(task, stage)}
                    onDelete={() => onDelete(task)}
                    readOnly={readOnly || !!task.deleted_at || task.archived}
                    onDrag={() => setDragging(task.id)}
                    onDragEnd={() => {
                      setDragging(undefined);
                      setOver(undefined);
                    }}
                  />
                ))}
              {data.counts &&
                tasks.filter((t) => t.stage === stage.id).length <
                  data.counts[stage.id] && (
                  <button
                    className="board-load-more"
                    disabled={data.loading}
                    onClick={() => data.loadMore(stage.id)}
                  >
                    加载更多 · 已显示{" "}
                    {tasks.filter((t) => t.stage === stage.id).length}/
                    {data.counts[stage.id]}
                  </button>
                )}
            </div>
          </section>
        ))}
      </div>
      <TaskStageConfirmation control={control} />
    </section>
  );
}

function TaskCard({
  task,
  parent,
  agents,
  busy,
  onOpen,
  onMove,
  onDelete,
  readOnly,
  onDrag,
  onDragEnd,
}: {
  task: Conversation;
  parent?: Pick<Conversation, "task_code" | "title">;
  agents: Agent[];
  busy: boolean;
  onOpen: (id: string) => void;
  onMove: (stage: TaskStage) => void;
  onDelete: () => void;
  readOnly: boolean;
  onDrag: () => void;
  onDragEnd: () => void;
}) {
  const owner = agents.find((agent) => agent.id === task.owner_agent_id);
  const actions = useItemActions(task.title, [
    { label: "打开", onSelect: () => onOpen(task.id) },
    ...(!readOnly
      ? taskStages
          .filter((s) => s.id !== task.stage)
          .map((s) => ({
            label: "移至" + s.label,
            onSelect: () => {
              if (!busy) onMove(s.id);
            },
          }))
      : []),
    {
      label: "删除任务",
      danger: true,
      icon: <Trash2 size={14} />,
      onSelect: onDelete,
    },
  ]);
  return (
    <article
      className="task-card"
      data-task-id={task.id}
      onContextMenu={actions.onContextMenu}
      draggable={!busy && !readOnly}
      onDragEnd={onDragEnd}
      onDragStart={(e) => {
        e.dataTransfer.setData("application/workbench-task", task.id);
        e.dataTransfer.effectAllowed = "move";
        onDrag();
      }}
    >
      <button className="task-card-open" onClick={() => onOpen(task.id)}>
        <span className="task-card-id">{task.task_code}</span>
        <strong>{task.title}</strong>
        {task.parent_issue_id && (
          <span className="task-card-context" title={parent?.title}>
            <GitBranch size={12} aria-hidden="true" />
            <span>
              {parent ? `${parent.task_code} · ${parent.title}` : "父任务"}
            </span>
          </span>
        )}
      </button>
      {actions.button}
      {actions.popup}
      <div className="task-card-meta">
        <small title={owner?.name}>{owner?.name ?? "未设置负责人"}</small>
        {task.execution_status &&
          !["succeeded", "skipped"].includes(task.execution_status) && (
            <Status value={task.execution_status} />
          )}
      </div>
    </article>
  );
}
