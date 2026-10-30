import type { AgentCreateValue } from "./values";

export const actionLabels: Record<string, string> = {
  "agents.read": "查看角色配置",
  "agents.create": "创建智能体",
  "agents.update": "修改指令与 SOP",
  "agents.bind_skills": "绑定与解绑 Skills",
  "agents.model": "设置模型与运行时",
  "agents.publish": "发布已有角色的新版本",
  "skills.read": "读取 Skills 与包内文本",
};
export const toolLabels: Record<string, string> = {
  workbench_list_agents: "查看角色目录",
  workbench_get_agent: "读取角色配置",
  workbench_list_skills: "查看 Skill 目录",
  workbench_get_skill: "读取 Skill",
  workbench_read_skill_file: "读取 Skill 文件",
  workbench_list_runtimes: "查看可用运行时",
  workbench_change_agents: "创建或完善智能体",
};
export type Rule = {
  mode: "deny" | "ask" | "allow";
  scope: "selected" | "created" | "all";
  agent_ids: string[];
  allow_protected: boolean;
};
export type PolicyConfig = {
  rules: Record<string, Rule>;
  skill_scope: "selected" | "all";
  skill_ids: string[];
  channel_ids: string[];
  conversation_ids: string[];
  execution_id: string | null;
  expires_at: number | null;
  max_changes_per_task: number;
  max_tool_calls_per_task: number;
  protected: boolean;
};
export type Policy = {
  agent_id: string;
  capability_authority?: string | null;
  revision: number;
  config: PolicyConfig;
};
export type Change = {
  kind: "create" | "update";
  agent_id: string | null;
  base_revision: number | null;
  before: AgentCreateValue | null;
  after: AgentCreateValue;
  impact: { workspaces: number; private_sessions: number };
};
export type Operation = {
  id: string;
  agent_id: string;
  agent_name: string;
  conversation_id: string | null;
  conversation_title: string | null;
  run_id: string;
  tool_name: string;
  status: string;
  digest: string;
  created_at: number;
  expires_at: number;
  plan?: { reason: string; changes: Change[] };
  result: {
    status?: string;
    message?: string;
    code?: string;
    agents?: { id: string; name: string; revision: number }[];
  };
};
export type TaskOption = {
  id: string;
  title: string;
  created_at: number;
  status: string;
};
