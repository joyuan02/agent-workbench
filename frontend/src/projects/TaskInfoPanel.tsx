import { useState, type ReactNode } from "react";
import { useQuery } from "../hooks";
import { Status, ErrorNote } from "../components/ui";
import type {
  Conversation,
  ConversationDetail,
  TaskLocation,
} from "../conversations/types";
import { useExecutionAction } from "../conversations/useExecutionAction";
import { openExperiment, type TaskNavigationData } from "./types";
import { WorkPanel } from "../assurance/WorkPanel";

type LinkedExperiment = {
  id: string;
  kind: string;
  title: string;
  status: import("../types").RunStatus;
  results: { name?: string; key: string; goal_met: number; total: number }[];
};
export function TaskInfoPanel({
  task,
  members,
  onOpenTask,
  onChanged,
  onArtifacts,
}: {
  task: ConversationDetail;
  members: ReactNode;
  onOpenTask: (location: TaskLocation) => void;
  onChanged: () => void;
  onArtifacts?: () => void;
}) {
  const [tab, setTab] = useState("overview");
  const nav = useQuery<TaskNavigationData>(
    "/conversations/" + task.id + "/navigation",
    5000,
  );
  const experiments = useQuery<LinkedExperiment[]>(
    "/conversations/" + task.id + "/experiments",
    5000,
  );
  const current = task.executions.find(
    (e) => e.id === task.control_execution_id,
  );
  const control = useExecutionAction(current?.id ?? "", onChanged);
  const taskLink = (item: Conversation) => (
    <button
      className="related-task"
      key={item.id}
      onClick={() =>
        onOpenTask({ kind: "workspace", conversation_id: item.id })
      }
    >
      <span>
        <code>{item.task_code}</code> {item.title}
      </span>
      <small>
        {
          (
            {
              prepare: "准备中",
              running: "运行中",
              review: "待审查",
              completed: "已完成",
            } as Record<string, string>
          )[item.stage]
        }
        {item.archived ? " · 已归档" : ""}
      </small>
    </button>
  );
  const children = nav.data?.children ?? [];
  return (
    <div className="task-info-panel">
      <div className="task-panel-tabs" role="tablist" aria-label="任务信息分类">
        {[
          ["overview", "概览"],
          ["work", "工作检查"],
          ["children", "子任务"],
          ["members", "智能体"],
          ["artifacts", "成果"],
          ["experiments", "实验"],
        ].map(([key, label]) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
          >
            {label}
            {key === "children" && children.length ? ` ${children.length}` : ""}
          </button>
        ))}
      </div>
      {tab === "overview" && (
        <div className="task-info-overview">
          <p>
            任务阶段{" "}
            <strong>
              {
                (
                  {
                    prepare: "准备中",
                    running: "运行中",
                    review: "待审查",
                    completed: "已完成",
                  } as Record<string, string>
                )[task.stage]
              }
            </strong>
          </p>
          <p>
            本轮执行{" "}
            {task.execution_status ? (
              <Status value={task.execution_status} />
            ) : (
              <span>尚未开始</span>
            )}
          </p>
          {current && (
            <div className="button-group">
              {["running", "queued", "waiting_dependencies"].includes(
                current.status,
              ) && (
                <button
                  className="button secondary small"
                  disabled={control.busy}
                  onClick={() => void control.act("pause")}
                >
                  暂停本轮
                </button>
              )}
              <button
                className="button secondary small"
                disabled={control.busy || current.status === "cancel_requested"}
                onClick={() => void control.act("cancel")}
              >
                {current.status === "cancel_requested"
                  ? "正在停止…"
                  : "停止本轮"}
              </button>
            </div>
          )}
          {(current?.error || task.execution_error) && (
            <p className="task-wait-reason">
              原因：{current?.error || task.execution_error}
            </p>
          )}
          {!!current?.wait_for.length && (
            <p className="task-wait-reason">
              此轮关联了 {current.wait_for.length}{" "}
              条指定执行，具体依赖与回执可在执行详情查看。
            </p>
          )}
          <ErrorNote message={control.error} />
          <p>
            子任务验收{" "}
            <strong>
              {children.filter((c) => c.stage === "completed").length}／
              {children.length} 已完成
            </strong>
          </p>
          <p>
            子任务执行{" "}
            <strong>
              {
                children.filter((c) => c.execution_status === "succeeded")
                  .length
              }
              ／{children.length} 已结束
            </strong>
          </p>
          {!!nav.data?.dependencies.length && (
            <details open>
              <summary>等待／引用的上游任务</summary>
              {nav.data.dependencies.map(taskLink)}
            </details>
          )}
          <details open>
            <summary>本任务智能体</summary>
            {members}
          </details>
        </div>
      )}
      {tab === "children" && (
        <div>
          <p className="muted">
            子任务是组织层级；执行等待关系在依赖设置中管理。
          </p>
          {children.map(taskLink)}
          {!children.length && <p className="quiet-empty">还没有子任务</p>}
          <button
            className="button secondary"
            disabled={!!task.deleted_at || nav.data?.project?.archived}
            onClick={() =>
              window.dispatchEvent(
                new CustomEvent("workbench-create-child", {
                  detail: {
                    parentIssueId: task.issue_id,
                    projectId: task.project_id ?? null,
                  },
                }),
              )
            }
          >
            新建子任务
          </button>
        </div>
      )}
      {tab === "members" && (
        <>
          <p className="muted">
            本任务状态与智能体在其他任务中的活动分别核对。
          </p>
          {members}
        </>
      )}
      {tab === "artifacts" && (
        <div>
          <p className="muted">查看正式成果版本、来源及本任务附件。</p>
          <button className="button secondary" onClick={onArtifacts}>
            查看当前成果
          </button>
          {task.materials?.map((m) => (
            <p key={m.id}>{m.name}</p>
          ))}
        </div>
      )}
      {tab === "work" && (
        <WorkPanel
          key={task.id}
          conversationId={task.id}
          ownerAgentId={task.owner_agent_id}
          onChanged={onChanged}
        />
      )}
      {tab === "experiments" && (
        <div>
          {experiments.data?.map((e) => (
            <button
              className="related-task"
              key={e.kind + e.id}
              onClick={() => openExperiment(e.kind, e.id)}
            >
              <strong>{e.title}</strong>
              <Status value={e.status} />
              <small>
                {e.results
                  .map(
                    (r) => `${r.name ?? r.key}：${r.goal_met}/${r.total} 达标`,
                  )
                  .join("；")}
              </small>
            </button>
          ))}
          {!experiments.data?.length && (
            <p className="muted">
              还没有关联实验。在场景实验详情中选择关联此任务。
            </p>
          )}
          <button
            className="button secondary"
            onClick={() =>
              window.dispatchEvent(
                new CustomEvent("workbench-project-view", {
                  detail: {
                    projectId: task.project_id ?? "unassigned",
                    view: "experiments",
                  },
                }),
              )
            }
          >
            前往场景实验
          </button>
          <ErrorNote message={experiments.error} />
        </div>
      )}
      <ErrorNote message={nav.error} />
    </div>
  );
}
