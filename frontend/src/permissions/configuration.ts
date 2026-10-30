import type { PolicyConfig, Rule } from "./types";

export const capabilityAuthority = "agent_config";
export const backendUpgradeMessage =
  "当前后台尚未加载新的功能权限规则，或权限信息不完整，请重启后台服务后刷新页面。";

export function supportsAgentCapabilities(
  value?: { capability_authority?: unknown } | null,
) {
  return value?.capability_authority === capabilityAuthority;
}

export function emptyManagementConfig(): PolicyConfig {
  return {
    rules: {},
    skill_scope: "selected",
    skill_ids: [],
    channel_ids: [],
    conversation_ids: [],
    execution_id: null,
    expires_at: null,
    max_changes_per_task: 5,
    max_tool_calls_per_task: 30,
    protected: false,
  };
}

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const strings = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");

export function readManagementConfig(value: unknown): PolicyConfig | null {
  if (!record(value) || !record(value.rules)) return null;
  const rules: Record<string, Rule> = {};
  for (const [action, rule] of Object.entries(value.rules)) {
    if (
      !record(rule) ||
      !["deny", "ask", "allow"].includes(String(rule.mode)) ||
      !["selected", "created", "all"].includes(String(rule.scope)) ||
      !strings(rule.agent_ids) ||
      typeof rule.allow_protected !== "boolean"
    )
      return null;
    rules[action] = rule as Rule;
  }
  if (
    !["selected", "all"].includes(String(value.skill_scope)) ||
    !strings(value.skill_ids) ||
    !strings(value.channel_ids) ||
    !strings(value.conversation_ids) ||
    !(value.execution_id === null || typeof value.execution_id === "string") ||
    !(
      value.expires_at === null ||
      (typeof value.expires_at === "number" &&
        Number.isFinite(value.expires_at))
    ) ||
    !Number.isSafeInteger(value.max_changes_per_task) ||
    !Number.isSafeInteger(value.max_tool_calls_per_task) ||
    typeof value.protected !== "boolean"
  )
    return null;
  // Only management fields enter the editable state or subsequent PUT request.
  return {
    rules,
    skill_scope: value.skill_scope as PolicyConfig["skill_scope"],
    skill_ids: value.skill_ids,
    channel_ids: value.channel_ids,
    conversation_ids: value.conversation_ids,
    execution_id: value.execution_id,
    expires_at: value.expires_at,
    max_changes_per_task: value.max_changes_per_task as number,
    max_tool_calls_per_task: value.max_tool_calls_per_task as number,
    protected: value.protected,
  };
}
