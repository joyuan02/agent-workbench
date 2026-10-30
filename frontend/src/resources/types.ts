export type ServiceConnection = {
  id: string;
  name: string;
  provider: string;
  provider_version?: string;
  kind: string;
  config: Record<string, unknown>;
  enabled: boolean;
  revision: number;
  has_credential: boolean;
  available?: boolean;
  unavailable_reason?: string;
  last_test?: {
    state?: string;
    checked_at?: number;
    revision?: number;
    message?: string;
    tested?: string[];
    isolation_ready?: boolean;
  };
};
export type ResearchPolicy = {
  mode: "off" | "urls" | "search";
  connection_id?: string | null;
  budget_mode?: "auto" | "custom";
  allowed_domains?: string[];
  excluded_domains?: string[];
  allowed_urls?: string[];
  max_searches?: number;
  max_reads?: number;
  max_searches_per_step?: number;
  max_reads_per_step?: number;
  require_evidence?: boolean;
  historical?: boolean;
  allow_task_egress?: boolean;
  require_verified_final_url?: boolean;
};
export type EnvironmentPolicy = {
  connection_id?: string | null;
  max_commands?: number;
  timeout_seconds?: number;
  agent_profile?: string;
  command_profile?: string;
};
export type ScenarioPolicy = {
  session_id?: string | null;
  bindings?: Record<string, string>;
};
export type Scenario = {
  id: string;
  title: string;
  positions: string[];
  revision: number;
  steps: number;
  max_steps: number;
  goal_met: boolean;
  config_hash: string;
  config?: unknown;
  state?: unknown;
  trace?: unknown;
};
export type ContextPolicy = {
  mode: "strict" | "dependencies" | "shared";
  reference_ids?: string[] | null;
  memory_entry_ids?: string[] | null;
};
export type DiagnosticCase = {
  id: string;
  source_conversation_id: string;
  agent_id: string;
  target_conversation_id: string;
  target_run_id: string | null;
  target_title: string;
  task_code: string | null;
  categories: string[];
  actions: string[];
  step_ids: string[];
  expires_at: number;
  revision: number;
  max_reads: number;
  used_reads: number;
  allow_egress: boolean;
  active: boolean;
};
export type RepairPlan = {
  id: string;
  case_id: string;
  action: string;
  step_key: string | null;
  reason: string;
  target_hash: string;
  status: string;
  result: Record<string, unknown>;
  revision: number;
};
