import { useRef, useState } from "react";
import { ApiError, post, request } from "../api";
import type { Conversation, TaskStage } from "./types";

export const taskStages: { id: TaskStage; label: string }[] = [
  { id: "prepare", label: "准备" },
  { id: "running", label: "运行中" },
  { id: "review", label: "人工审查" },
  { id: "completed", label: "已完成" },
];
function taskIdentity(task: Conversation) {
  return JSON.stringify([
    task.title,
    task.description,
    task.owner_agent_id,
    task.description_mentions,
    task.run_settings,
    task.parent_issue_id,
    task.archived,
  ]);
}
export function useTaskStage(onChanged: () => void) {
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const [confirmation, setConfirmation] = useState<{
    task: Conversation;
    stage: TaskStage;
  }>();
  const pending = useRef(
    new Map<
      string,
      { key: string; payload: { stage: TaskStage; expected_revision: number } }
    >(),
  );
  const inFlight = useRef(new Set<string>());
  const move = async (
    task: Conversation,
    stage: TaskStage,
    confirmedRevision?: number,
  ) => {
    if (inFlight.current.has(task.id) || task.stage === stage) return;
    inFlight.current.add(task.id);
    setBusy(task.id);
    setError(undefined);
    try {
      let operation = pending.current.get(task.id);
      if (!operation || operation.payload.stage !== stage) {
        const current = await request<Conversation>(
          "/conversations/" + task.id,
        );
        if (current.stage === stage) {
          onChanged();
          return current;
        }
        const ending =
          stage === "completed" &&
          !!current.execution_status &&
          [
            "queued",
            "running",
            "waiting_dependencies",
            "paused",
            "pause_requested",
            "cancel_requested",
          ].includes(current.execution_status);
        if (ending && confirmedRevision !== current.revision) {
          setConfirmation({ task: current, stage });
          return;
        }
        if (
          confirmedRevision !== undefined &&
          confirmedRevision !== current.revision
        )
          throw new Error("任务已变化，请查看更新后重新操作");
        if (
          stage === "running" &&
          (current.stage !== task.stage ||
            taskIdentity(current) !== taskIdentity(task))
        )
          throw new Error("任务要求或阶段已变化，请查看更新后重新开始");
        operation = {
          key: crypto.randomUUID(),
          payload: { stage, expected_revision: current.revision },
        };
        pending.current.set(task.id, operation);
      }
      // A lost response must replay the same operation, even if the task has advanced.
      const result = await post<Conversation>(
        "/conversations/" + task.id + "/stage",
        operation.payload,
        { "Idempotency-Key": operation.key },
      );
      pending.current.delete(task.id);
      onChanged();
      return result;
    } catch (cause) {
      if (cause instanceof ApiError && cause.status < 500)
        pending.current.delete(task.id);
      setError(cause instanceof Error ? cause.message : "阶段变更失败");
      onChanged();
    } finally {
      inFlight.current.delete(task.id);
      setBusy(undefined);
    }
  };
  return {
    move,
    busy,
    error,
    confirmation,
    dismiss: () => setConfirmation(undefined),
    confirm: () => {
      if (!confirmation) return;
      const current = confirmation;
      setConfirmation(undefined);
      void move(current.task, current.stage, current.task.revision);
    },
  };
}
