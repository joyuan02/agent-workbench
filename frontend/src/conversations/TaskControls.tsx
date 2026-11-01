import { Pause, Play } from "lucide-react";
import { ErrorNote, Status } from "../components/ui";
import type { Agent } from "../types";
import type { ConversationDetail, TaskStage } from "./types";
import { taskStages, useTaskStage } from "./taskStages";
import { TaskStageConfirmation } from "./TaskStageConfirmation";
import {
  ContinueExecution,
  continuationMessage,
  executionMode,
} from "./ExecutionPolicy";

export function TaskControls({
  task,
  agents,
  onChanged,
  onEdit,
}: {
  task: ConversationDetail;
  agents: Agent[];
  onChanged: () => void;
  onEdit: () => void;
}) {
  const control = useTaskStage(onChanged);
  const progress =
    "task_progress" in task
      ? (task.task_progress as { delivered: number; total: number })
      : undefined;
  const owner = agents.find((a) => a.id === task.owner_agent_id);
  const current =
    task.executions.find((e) => e.id === task.active_task_execution_id) ??
    task.executions[0];
  return (
    <div className="task-controls-shell">
      <div className="task-controls">
        <label>
          阶段{" "}
          <select
            aria-label="任务阶段"
            value={task.stage}
            disabled={!!control.busy}
            onChange={(e) =>
              void control.move(task, e.target.value as TaskStage)
            }
          >
            {taskStages.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
        {task.execution_status &&
          (task.execution_status === "succeeded" ? (
            <span className="status status-succeeded">本轮执行结束</span>
          ) : (
            <Status value={task.execution_status} />
          ))}
        {progress && (
          <small className="task-step-progress">
            步骤 {progress.delivered}/{progress.total}
          </small>
        )}
        {
          <small className="task-call-budget">
            {(task.cycle_execution_mode ?? executionMode(task.run_settings)) ===
            "auto"
              ? "自动执行"
              : "自定义限制"}
          </small>
        }
        {task.preflight_warnings &&
          task.preflight_warnings.length > 0 &&
          task.stage !== "completed" && (
            <details className="task-preflight">
              <summary>
                运行检查 · {task.preflight_warnings.length} 项提醒
              </summary>
              <div className="preflight-popover">
                {task.preflight_warnings.map((warning, i) => (
                  <p key={warning.code + i}>{warning.message}</p>
                ))}
              </div>
            </details>
          )}
        <button className="task-owner" onClick={onEdit}>
          负责人：{owner?.name ?? "未设置"}
        </button>
        {current?.can_continue ? (
          <ContinueExecution
            key={current.id}
            compact
            execution={current}
            onChanged={onChanged}
          />
        ) : task.stage === "running" ? (
          <button
            className="button secondary"
            disabled={!!control.busy}
            onClick={() => void control.move(task, "prepare")}
          >
            <Pause size={14} />
            暂停
          </button>
        ) : (
          <button
            className="button primary"
            disabled={!!control.busy || task.archived}
            onClick={() => void control.move(task, "running")}
          >
            <Play size={14} />
            {control.busy ? "启动中…" : "开始运行"}
          </button>
        )}
      </div>
      {current?.can_continue && (
        <details className="task-protection-note">
          <summary>{current.error || "运行保护已暂停"} · 继续说明</summary>
          <p>{continuationMessage(current)}</p>
        </details>
      )}
      <ErrorNote message={control.error} />
      <TaskStageConfirmation control={control} />
    </div>
  );
}
