import type { Attempt, TaskLocation } from "../conversations/types";
import type { ModelSpec } from "../types";
export type Invocation = {
  id: string;
  run_id: string;
  workflow_id: string;
  step_key: string;
  phase: string;
  status: string;
  started_at: number;
  finished_at: number | null;
  call_count: number;
  agent_name: string;
  agent_version: number;
  task_code: string | null;
  task_title: string;
  task_deleted: boolean;
  conversation_id: string | null;
  kind: TaskLocation["kind"];
  source: {
    kind: "user" | "planned_handoff" | "agent_handoff";
    names: string[];
    step_keys: string[];
  };
};
export type HistoryPage = {
  agent_name: string;
  agent_deleted: boolean;
  items: Invocation[];
  next_cursor: string | null;
};
export type InvocationDetail = Invocation & {
  artifact_id: string | null;
  attempts: (Attempt & {
    agent_version: number | null;
    model: ModelSpec;
    input_ids: string[];
    skill_ids: string[];
  })[];
  events: {
    id: number;
    kind: string;
    created_at: number;
    payload: Record<string, unknown>;
  }[];
};
export const historyStatuses: Record<string, string> = {
  running: "运行中",
  queued: "等待重试",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  paused: "已暂停",
  blocked: "受阻",
};
