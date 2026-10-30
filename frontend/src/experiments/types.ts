import type { RunStatus } from "../types";
export type RuleAction = {
  name: string;
  changes: Record<string, number>;
  requires_at_least?: Record<string, number>;
};
export type RuleEnvironment = {
  name?: string;
  initial: Record<string, number>;
  lower_bounds?: Record<string, number>;
  upper_bounds?: Record<string, number>;
  goals_at_least: Record<string, number>;
  actions: RuleAction[];
  max_steps: number;
};
export type Strategy = { key: string; name?: string | null; actions: string[] };
export type Position = { observed_keys: string[]; action_names: string[] };
export type AgentPlan = {
  key: string;
  name: string;
  bindings: { agent_id: string; position: string }[];
};
export type NegotiationScenario = {
  buyer_min: number;
  buyer_max: number;
  seller_min: number;
  seller_max: number;
  max_rounds: number;
  seed: number;
};
export type NegotiationPolicy = {
  key: string;
  name: string;
  kind: "fixed" | "concession";
  initial_fraction: number;
  concession_step: number;
  accept_counter: boolean;
};
export type Template = {
  id: string;
  title: string;
  kind: "rules" | "negotiation";
  revision: number;
  project_id?: string | null;
  builtin: boolean;
  description?: string;
  definition: {
    environment?: RuleEnvironment;
    positions?: Record<string, Position>;
    strategies?: Strategy[];
    scenario?: NegotiationScenario;
    cases?: number;
    initial_fraction?: number;
    concession_step?: number;
    policies?: NegotiationPolicy[];
  };
};
export type ExperimentResult = {
  key: string;
  name?: string;
  goal_met: number;
  legal: number;
  total: number;
  completed?: number;
  mean_buyer_utility?: number | null;
  mean_rounds?: number | null;
  cases?: unknown[];
};
export type Trial = {
  plan_key: string;
  plan_name?: string;
  case_index: number;
  repetition?: number;
  state?: Record<string, number>;
  goal_met?: boolean | null;
  legal?: boolean | null;
  status?: RunStatus;
  steps?: number;
  missing_goals?: { name: string; actual: number; required: number }[];
  trajectory?: {
    action?: string;
    before?: Record<string, number>;
    after?: Record<string, number>;
    status?: string;
    position?: string;
    step_id?: string;
  }[];
  conversation_id?: string;
  scene_id?: string;
  error?: string;
  execution?: { steps: unknown[]; usage_report?: unknown };
  environment_hash?: string;
};
export type CenterRecord = {
  id: string;
  kind: "rules" | "agent" | "negotiation";
  title: string;
  project_id: string | null;
  status: RunStatus;
  mode: string;
  model_cost: string;
  template_title: string;
  created_at: number;
  config_hash: string;
  result_hash?: string;
  results: ExperimentResult[];
  baseline_results?: ExperimentResult[];
  independent_cases: number;
  completed_episodes: number;
  total_episodes: number;
  trials?: Trial[];
  episodes?: {
    id: string;
    case_index: number;
    policy_key: string;
    business_outcome: string;
    result: Record<string, unknown>;
  }[];
  linked_tasks?: { id: string; title: string }[];
  config?: Record<string, unknown>;
};
export const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;
export const identifier = () =>
  "plan_" + crypto.randomUUID().replaceAll("-", "").slice(0, 16);
