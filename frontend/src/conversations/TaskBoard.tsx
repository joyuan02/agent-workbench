import { Plus, ArrowUpRight, GitBranch, Trash2 } from "lucide-react";
import { useItemActions } from "../components/ItemActions";
import { useState } from "react";
import type { Agent } from "../types";
import { ErrorNote, Status } from "../components/ui";
import type { Conversation, TaskStage } from "./types";
import { taskStages, useTaskStage } from "./taskStages";

export function TaskBoard({
  tasks,
  allTasks,
  agents,
  onOpen,
  onChanged,
  onCreate,
  onDelete,
}: {
  tasks: Conversation[];
  allTasks: Conversation[];
  agents: Agent[];
  onOpen: (id: string) => void;
  onChanged: () => void;
  onCreate: () => void;
  onDelete: (task: Conversation) => void;
}) {
  const control = useTaskStage(onChanged);
  const [over, setOver] = useState<TaskStage>();
  return (
    <section className="task-board-pane" aria-label="任务看板">
      <header>
        <h1>任务</h1>
        <span className="board-total">{tasks.length}</span>
        <button className="button primary" onClick={onCreate}>
          <Plus size={15} />
          新建任务
        </button>
      </header>
      <ErrorNote message={control.error} />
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
              if (task) void control.move(task, stage.id);
            }}
          >
            <h2>
              {stage.label}
              <small>{tasks.filter((t) => t.stage === stage.id).length}</small>
            </h2>
            <div className="task-column-items">
              {tasks
                .filter((t) => t.stage === stage.id)
                .map((task) => (
                  <TaskCard
                    key={task.id}
                    task={task}
                    parent={allTasks.find(
                      (item) => item.issue_id === task.parent_issue_id,
                    )}
                    agents={agents}
                    busy={!!control.busy}
                    onOpen={onOpen}
                    onMove={(stage) => void control.move(task, stage)}
                    onDelete={() => onDelete(task)}
                  />
                ))}
            </div>
          </section>
        ))}
      </div>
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
}: {
  task: Conversation;
  parent?: Conversation;
  agents: Agent[];
  busy: boolean;
  onOpen: (id: string) => void;
  onMove: (stage: TaskStage) => void;
  onDelete: () => void;
}) {
  const actions = useItemActions(task.title, [
    { label: "打开", onSelect: () => onOpen(task.id) },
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
      draggable={!busy}
      onDragStart={(e) => {
        e.dataTransfer.setData("application/workbench-task", task.id);
        e.dataTransfer.effectAllowed = "move";
      }}
    >
      <button className="task-card-open" onClick={() => onOpen(task.id)}>
        <span className="task-card-id">
          <span>{task.task_code}</span>
          <ArrowUpRight size={13} />
        </span>
        {task.parent_issue_id && (
          <span className="task-card-context">
            <GitBranch size={12} />
            {parent?.task_code ?? "父任务"} · {parent?.title ?? ""}
          </span>
        )}
        <strong>{task.title}</strong>
      </button>
      {actions.button}
      {actions.popup}
      <small>
        {agents.find((a) => a.id === task.owner_agent_id)?.name ??
          "未设置负责人"}
      </small>
      {task.execution_status && <Status value={task.execution_status} />}
      <select
        aria-label={task.title + "的阶段"}
        value={task.stage}
        disabled={!!busy}
        onChange={(e) => onMove(e.target.value as TaskStage)}
      >
        {taskStages.map((s) => (
          <option key={s.id} value={s.id}>
            {s.label}
          </option>
        ))}
      </select>
    </article>
  );
}
