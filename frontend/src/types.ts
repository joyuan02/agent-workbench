export type ModelSpec = {
  provider: string;
  driver_version?: string | null;
  driver_options?: Record<string, unknown>;
  channel_id?: string | null;
  model: string;
  temperature: number;
  max_output_tokens: number;
};
export type AgentConfig = {
  learned_rules?: import("./assurance/types").LearnedRule[];
  work_contract?: import("./assurance/types").WorkContract;
  capability_ids?: string[];
  delivery_checks?: {
    kind: "json_object" | "required_keys" | "number_equals";
    keys?: string[];
    path?: string[];
    expected?: number | null;
    tolerance?: number;
  }[];
  output_requirements?: string[];
  instructions: string;
  sop: string[];
  skill_version_ids: string[];
  model: ModelSpec;
};
export type Agent = {
  id: string;
  name: string;
  description: string;
  revision: number;
  version_id: string;
  config: AgentConfig;
  created_at: number;
};
export type SkillFile = {
  id: string;
  path: string;
  size: number;
  content_hash: string;
  is_text: boolean;
};
export type Skill = {
  binding_count?: number;
  id: string;
  revision: number;
  name: string;
  description: string;
  content: string;
  content_hash: string;
  package_hash: string | null;
  source: {
    kind?: string;
    name?: string;
    url?: string;
    repository?: string;
    commit?: string;
    ref?: string;
    path?: string;
    entrypoint?: string;
  };
  metadata: Record<string, unknown>;
  dependencies?: {
    required_capability_ids?: string[];
    missing_capability_ids?: string[];
    declared?: Record<string, unknown>;
  };
  files: SkillFile[];
  created_at: number;
};
export type Participant = {
  slot: string;
  agent_version_id: string;
  responsibility: string;
};
export type IssueConfig = {
  goal: string;
  background: string;
  constraints: string;
  acceptance: string;
  participants: Participant[];
  mode: "single" | "review" | "independent";
  rounds: number;
  max_calls: number;
  input_artifact_ids: string[];
};
export type Issue = {
  id: string;
  title: string;
  parent_id: string | null;
  revision: number;
  revision_id: string;
  dependency_ids: string[];
  config: IssueConfig;
  created_at: number;
};
export type RunStatus =
  | "draft"
  | "waiting_dependencies"
  | "queued"
  | "running"
  | "pause_requested"
  | "paused"
  | "cancel_requested"
  | "succeeded"
  | "partial"
  | "failed"
  | "cancelled"
  | "skipped";
export type IssueRun = {
  execution_policy?: { mode: "auto" | "custom" };
  id: string;
  workflow_run_id: string;
  issue_id: string | null;
  title: string;
  status: RunStatus;
  used_calls: number;
  max_calls: number;
  error: string | null;
  finish_reason: string | null;
  bound_input_ids: string[];
  dependencies: { run_id: string; artifact_id: string | null }[];
  created_at: number;
  finished_at: number | null;
};
export type Workflow = {
  execution_mode?: "auto" | "custom";
  id: string;
  title: string;
  status: RunStatus;
  used_calls: number;
  max_calls: number;
  created_at: number;
  finished_at: number | null;
};
export type Artifact = {
  id: string;
  issue_run_id: string;
  title: string;
  output_slot: string;
  content_hash: string;
  input_refs: string[];
  validation: { provider: string; scope: string; semantic_review: string };
  content?: string;
  created_at: number;
};
export type RunEvent = {
  id: number;
  issue_run_id: string | null;
  kind: string;
  payload: Record<string, unknown>;
  created_at: number;
};
export type WorkflowDetail = Workflow & {
  runs: IssueRun[];
  artifacts: Artifact[];
  events: RunEvent[];
  snapshot: {
    nodes: { issue_id: string; title: string; source_issue_ids: string[] }[];
  };
};
export type Preview = {
  plan_hash: string;
  nodes: {
    issue_id: string;
    title: string;
    source_issue_ids: string[];
    steps: { phase: string; slot: string }[];
    config: IssueConfig;
    participants: {
      name: string;
      agent_config: AgentConfig;
      channel?: ChannelSnapshot | null;
    }[];
  }[];
  max_calls: number;
  requested_issue_ids: string[];
};
export type ConnectionConfig = {
  vendor: string;
  protocol: string;
  adapter_id?: string;
  adapter_version?: string;
  adapter_options?: Record<string, unknown>;
  base_url: string;
  default_model: string;
  timeout_seconds: number;
  streaming?: boolean;
  connect_timeout_seconds?: number;
  first_response_timeout_seconds?: number;
  idle_timeout_seconds?: number;
  total_timeout_seconds?: number;
  context_window_tokens?: number | null;
  max_output_tokens?: number | null;
  model_profiles?: ModelProfile[];
  account_group?: string | null;
  max_concurrent_calls?: number;
  requests_per_minute?: number | null;
  stream_usage?: boolean;
  count_input_tokens?: boolean;
  requires_api_key: boolean;
  send_temperature: boolean;
  token_parameter: "max_tokens" | "max_completion_tokens";
  enable_thinking: boolean | null;
  reasoning_effort?:
    "none" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max" | null;
};
export type ChannelSnapshot = {
  id: string;
  name: string;
  version_id: string;
  revision: number;
  config: ConnectionConfig;
  config_hash: string;
};
export type ChannelTestResult = {
  ok: boolean;
  code: string;
  message: string;
  checked_at: number;
  elapsed_ms: number;
  model: string;
  version_id: string;
};
export type Channel = {
  id: string;
  name: string;
  revision: number;
  version_id: string;
  enabled: boolean;
  config: ConnectionConfig;
  has_credential: boolean;
  last_test: ChannelTestResult | null;
  created_at: number;
};
export type Health = {
  capabilities?: Record<string, boolean>;
  capability_authority?: string | null;
  status: string;
  active_workers: number;
  live_ready: boolean;
  configured_model: string;
  legacy_live_ready: boolean;
  channel_count: number;
  ready_channels: number;
  storage: string;
  version: string;
};
export type Policy = {
  key: string;
  name: string;
  kind: "fixed" | "concession";
  initial_fraction: number;
  concession_step: number;
  accept_counter: boolean;
};
export type Scenario = {
  buyer_min: number;
  buyer_max: number;
  seller_min: number;
  seller_max: number;
  max_rounds: number;
  seed: number;
};
export type EpisodeResult = {
  business_outcome: string;
  deal_price: number | null;
  buyer_utility: number;
  seller_utility: number;
  rounds: number;
  trade_feasible: boolean;
  case: {
    buyer_budget: number;
    seller_reserve: number;
    seller_margin: number;
    seller_concession: number;
  };
  assumptions: string;
};
export type Episode = {
  id: string;
  case_index: number;
  policy_key: string;
  status: RunStatus;
  business_outcome: string;
  result: EpisodeResult;
  trajectory?: {
    round: number;
    buyer_action: { kind: string; amount: number };
    seller_response?: string;
    seller_counter?: number | null;
    deal: boolean;
    deal_price?: number | null;
    event?: string;
  }[];
};
export type Experiment = {
  id: string;
  title: string;
  status: RunStatus;
  config_hash: string;
  config: { cases: number; scenario: Scenario; policies: Policy[] };
  completed_episodes: number;
  total_episodes: number;
  statistics: {
    key: string;
    name: string;
    completed: number;
    successes: number;
    success_rate: number | null;
    mean_buyer_utility: number | null;
    mean_rounds: number | null;
    outcomes: Record<string, number>;
  }[];
  error: string | null;
  created_at: number;
  finished_at: number | null;
  episodes?: Episode[];
};

export type ModelProfile = {
  model: string;
  context_tokens?: number | null;
  max_output_tokens?: number | null;
  protocol?: string | null;
  token_parameter?: string | null;
  streaming?: boolean | null;
  tools?: boolean | null;
  vision?: boolean | null;
  max_images?: number | null;
  max_image_bytes?: number | null;
  stream_usage?: boolean | null;
  structured_output?: boolean | null;
  temperature?: boolean | null;
  reasoning_efforts?: string[];
  token_counting?: string;
  source?: string;
  source_url?: string | null;
  updated_at?: string | null;
};
