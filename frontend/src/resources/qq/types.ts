import type { Binding } from "../../projects/workflows/types";

export type Bot = {
  app_id: string;
  label: string;
  mode: "master" | "agent";
  enabled: boolean;
  agent_version_id?: string | null;
  has_secret: boolean;
  status: string;
};

export type Target = {
  app_id: string;
  status: string;
  active?: boolean;
  allow_publish?: boolean;
  grant_count?: number;
  pending_id?: string;
  pending_proof?: string;
};

export type Alias = {
  workflow_id: string;
  revision: number;
  static_bindings: Record<string, Binding>;
};

export type Destination = {
  id: string;
  label: string;
  chat_scope: "c2c" | "group";
  project_id?: string | null;
  allow_start: boolean;
  workflow_aliases: Record<string, Alias>;
  active: boolean;
  targets: Target[];
};

export type Publication = {
  id: string;
  app_id: string;
  run_id: string;
  node_key: string;
  status: string;
  text: string;
};

export type Settings = { bots: Bot[]; destinations: Destination[] };
export type PairCode = { code: string; expires_at: number };

export const botStatuses: Record<string, string> = {
  offline: "离线",
  connecting: "连接中",
  connected: "已连接",
  disconnected: "连接已断开",
  error: "连接出错",
  disabled: "已停用",
  dependency_missing: "缺少 QQ 连接依赖",
};

export const isTargetBound = (target?: Target) =>
  target?.active ?? target?.status === "paired";
