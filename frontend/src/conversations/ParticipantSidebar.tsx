import { useState } from "react";
import { AlertCircle, PanelRightClose, RotateCcw } from "lucide-react";
import type {
  AgentActivity,
  ConversationDetail,
  Participant,
  TaskLocation,
} from "./types";
import { ErrorNote, Modal } from "../components/ui";
import { useExecutionAction } from "./useExecutionAction";
import { TaskInfoPanel } from "../projects/TaskInfoPanel";

export const activityLabels: Record<string, string> = {
  idle: "空闲",
  waiting: "等待前序",
  queued: "排队中",
  running: "运行中",
  delivered: "已交付",
  human_input: "等待确认",
  failed: "失败",
  paused: "已暂停",
  recovering: "恢复中",
  blocked: "受阻",
  skipped: "已跳过",
  cancelled: "已取消",
};
function Recovery({
  step,
  onChanged,
  onOpenRun,
}: {
  step: Participant["steps"][number];
  onChanged: () => void;
  onOpenRun: (id: string) => void;
}) {
  const { act, busy, error } = useExecutionAction(step.execution_id, onChanged);
  return (
    <div className="member-notice-step">
      <strong>{step.instruction}</strong>
      <p>{step.reason}</p>
      <div className="member-notice-actions">
        {step.can_retry &&
          (step.status === "failed" || step.state === "blocked") && (
            <button
              className="button secondary"
              disabled={busy}
              onClick={() => void act("retry", step.key)}
            >
              <RotateCcw size={13} />
              {busy ? "提交中…" : "重试"}
            </button>
          )}
        {step.run_id && (
          <button
            className="button ghost"
            onClick={() => onOpenRun(step.run_id!)}
          >
            查看运行记录
          </button>
        )}
      </div>
      <ErrorNote message={error} />
    </div>
  );
}
function ActivityLink({
  activity,
  onOpenTask,
}: {
  activity: AgentActivity;
  onOpenTask: (location: TaskLocation) => void;
}) {
  const label =
    activity.task_code ?? (activity.kind === "private" ? "私聊" : "任务");
  return (
    <button
      className="member-task-link"
      disabled={!activity.conversation_id}
      title={activity.title + (activity.cancelling ? " · 正在取消" : "")}
      onClick={() => {
        if (activity.conversation_id)
          onOpenTask({
            conversation_id: activity.conversation_id,
            kind: activity.kind,
            step_id: activity.step_id,
            run_id: activity.run_id,
          });
      }}
    >
      {label} · 运行中
    </button>
  );
}
export function ParticipantSidebar({
  task,
  open,
  drawer,
  onClose,
  onChanged,
  onOpenRun,
  onOpenTask,
  onOpenAgent,
  onArtifacts,
}: {
  task: ConversationDetail;
  open: boolean;
  drawer: boolean;
  onClose: () => void;
  onChanged: () => void;
  onOpenRun: (id: string) => void;
  onOpenTask: (location: TaskLocation) => void;
  onOpenAgent: (member: Participant) => void;
  onArtifacts?: () => void;
}) {
  const [notice, setNotice] = useState<Participant>();
  const [activities, setActivities] = useState<Participant>();
  const currentNotice =
    task.participants.find((item) => item.agent_id === notice?.agent_id) ??
    notice;
  const currentActivities =
    task.participants.find((item) => item.agent_id === activities?.agent_id) ??
    activities;
  const body = (
    <div className="participant-list">
      {!task.participants.length && <p className="muted">尚未安排成员</p>}
      {task.participants.map((member) => {
        const active = member.active_tasks ?? [];
        const currentActivity = active.find(
          (a) => a.conversation_id === task.id,
        );
        const warning = [
          "failed",
          "human_input",
          "recovering",
          "blocked",
        ].includes(member.state);
        return (
          <article
            key={member.agent_id}
            className="participant-card"
            data-state={active.length ? "running" : "idle"}
          >
            <span
              className={"activity-dot " + (active.length ? "running" : "idle")}
              aria-hidden="true"
            />
            <button
              className="member-name"
              title={member.name + " · 运行历史"}
              onClick={() => {
                if (drawer) onClose();
                onOpenAgent(member);
              }}
            >
              {member.name}
            </button>
            <div className="member-current">
              <small className="member-task-state">
                本任务：
                {activityLabels[member.state] ?? member.state ?? "状态未确认"}
              </small>
              {active.length ? (
                <>
                  {!currentActivity && (
                    <small className="member-other-task">其他任务：</small>
                  )}
                  <ActivityLink
                    activity={currentActivity ?? active[0]}
                    onOpenTask={(location) => {
                      if (drawer) onClose();
                      onOpenTask(location);
                    }}
                  />
                </>
              ) : (
                <span className="member-idle">
                  {member.state === "queued" ? "排队中" : "空闲"}
                </span>
              )}
              {active.length > 1 && (
                <button
                  className="member-more-active"
                  aria-label={member.name + "的全部运行任务"}
                  onClick={() => {
                    if (drawer) onClose();
                    setActivities(member);
                  }}
                >
                  +{active.length - 1}
                </button>
              )}
              {warning && !task.deleted_at && (
                <button
                  className="member-warning icon-button"
                  aria-label={
                    member.name + " · " + activityLabels[member.state]
                  }
                  title={activityLabels[member.state]}
                  onClick={() => {
                    if (drawer) onClose();
                    setNotice(member);
                  }}
                >
                  <AlertCircle size={13} />
                </button>
              )}
            </div>
          </article>
        );
      })}
    </div>
  );
  return (
    <>
      {open &&
        (drawer ? (
          <Modal title="任务信息" onClose={onClose}>
            <div className="participant-drawer">
              <TaskInfoPanel
                task={task}
                members={body}
                onOpenTask={onOpenTask}
                onChanged={onChanged}
                onArtifacts={onArtifacts}
              />
            </div>
          </Modal>
        ) : (
          <aside className="participant-sidebar" aria-label="任务成员">
            <header className="participant-heading">
              <h2>任务信息</h2>
              <button
                className="icon-button"
                aria-label="收起任务成员"
                onClick={onClose}
              >
                <PanelRightClose size={16} />
              </button>
            </header>
            <TaskInfoPanel
              task={task}
              members={body}
              onOpenTask={onOpenTask}
              onChanged={onChanged}
              onArtifacts={onArtifacts}
            />
          </aside>
        ))}
      {currentNotice && (
        <Modal
          title={
            currentNotice.name +
            " · " +
            (activityLabels[currentNotice.state] ?? "运行详情")
          }
          onClose={() => setNotice(undefined)}
        >
          <p>{currentNotice.reason}</p>
          {currentNotice.steps
            .filter((step) =>
              ["failed", "blocked", "human_input", "recovering"].includes(
                step.state ?? "",
              ),
            )
            .map((step) => (
              <Recovery
                key={step.execution_id + step.key}
                step={step}
                onChanged={() => {
                  setNotice(undefined);
                  onChanged();
                }}
                onOpenRun={(id) => {
                  setNotice(undefined);
                  onOpenRun(id);
                }}
              />
            ))}
        </Modal>
      )}
      {currentActivities && (
        <Modal
          title={currentActivities.name + " · 当前运行"}
          onClose={() => setActivities(undefined)}
        >
          <div className="member-active-list">
            {currentActivities.active_tasks.map((activity) => (
              <div key={activity.run_id}>
                <ActivityLink
                  activity={activity}
                  onOpenTask={(location) => {
                    setActivities(undefined);
                    onOpenTask(location);
                  }}
                />
                <small>{activity.title}</small>
              </div>
            ))}
          </div>
        </Modal>
      )}
    </>
  );
}
