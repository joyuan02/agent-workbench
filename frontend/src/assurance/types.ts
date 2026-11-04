import type { Conversation } from "../conversations/types";

export type Checkpoint = {
  key: string;
  title: string;
  kind: "obligation" | "preference" | "conditional" | "external";
  required: boolean;
};
export type WorkContract = {
  version: number;
  mode: "off" | "adaptive" | "required";
  checkpoints: Checkpoint[];
};
export type Profile = {
  purpose: string;
  use_when: string;
  avoid_when: string;
  inputs: string;
  output: string;
  dependencies: string;
  verification: string;
};
export type Parameter = {
  key: string;
  label: string;
  value: string;
  unit: string;
  basis: string;
  scenario: string;
  provenance: string;
  source: string;
  expression: string;
};
export type NumericCheck = {
  key: string;
  title: string;
  left: string;
  operator: "eq" | "le" | "ge";
  right: string;
  unit: string;
  hard: boolean;
};
export type Question = {
  source_artifact_id?: string | null;
  owner_decision?: boolean;
  decision_for_artifact_id?: string | null;
  key: string;
  claim: string;
  original: string;
  question: string;
  resolution: string;
  status: string;
  basis: string;
  blocks_stage: string;
  verification: string;
};
export type Experience = {
  key: string;
  lesson: string;
  scope: string;
  basis: string;
  status: "candidate" | "adopted" | "withdrawn";
  expires_when: string;
};
export type Notebook = {
  share_project_parameters: boolean;
  claims: Claim[];
  improvements: ImprovementDraft[];
  allow_partial_sources: boolean;
  auto_review: boolean;
  review_agent_id: string | null;
  revision_agent_id: string | null;
  max_review_cycles: number;
  required_task_ids: string[];
  parameters: Parameter[];
  checks: NumericCheck[];
  questions: Question[];
  experiences: Experience[];
  target_stage: string;
  adopted_artifact_id: string | null;
};
export type Calculation = {
  parameters: (Parameter & { computed: string })[];
  checks: (NumericCheck & {
    passed: boolean;
    left_value: string;
    right_value: string;
  })[];
};
export type WorkValidation = {
  claims: Claim[];
  skill_results?: {
    skill_id: string;
    status: string;
    evidence: string;
    reason: string;
  }[];
  calculations?: { id: string; purpose: string; result: Calculation }[];
  status: string;
  meaning: string;
  pending_checkpoints: string[];
  blocking_questions: string[];
  questions: Question[];
  lessons: string[];
  checkpoint_results: { key: string; status: string; evidence: string }[];
};

export type Claim = {
  key: string;
  text: string;
  kind: "reported_fact" | "inference" | "assumption";
  status: "active" | "revised" | "withdrawn";
  basis: string;
  change_reason: string;
};
export type ImprovementDraft = {
  id: string;
  agent_id: string;
  base_version_id: string;
  base_revision: number;
  scope_kind: "task" | "project" | "role";
  scope_id: string;
  experience_keys: string[];
  additional_sop: string;
  status: "draft" | "published";
  published_version_id: string | null;
};
export type LearnedRule = {
  id: string;
  scope_kind: "task" | "project" | "role";
  scope_id: string;
  notebook_revision_id: string;
  source_conversation_id: string;
  source_conversation_kind?: "workspace" | "private";
  draft_id: string;
  content_hash: string;
};
export type WorkStep = {
  step_id: string;
  draft_available?: boolean;
  last_feedback?: { message: string };
  followup?: { status: string; message?: string; conversation_id?: string };
  key: string;
  status: string;
  work_state: string;
  plan?: {
    approach: string;
    skills: { skill_id: string; use: boolean; reason: string }[];
  };
  loaded_skill_ids: string[];
  artifact_id?: string;
  validation?: WorkValidation;
  report: { outcome?: string; lessons?: string[] };
};
export type WorkSummary = {
  revision_choices: { id: string; label: string; conversation_id: string }[];
  kind: "workspace" | "private";
  review_questions: Question[];
  notebook: {
    revision: number;
    data: Notebook;
    calculation: Calculation;
    shared_sources?: {
      conversation_id: string;
      title: string;
      revision: number;
    }[];
    inherited_parameter_keys?: string[];
    inherited_check_keys?: string[];
  };
  source_choices: Conversation[];
  executions: {
    id: string;
    status: string;
    created_at: number;
    reference_count: number;
    parameter_stale?: boolean;
    coverage: {
      required: number;
      provided: number;
      complete: boolean;
      missing_task_ids: string[];
    };
    steps: WorkStep[];
  }[];
};
