export type Role = { key: string; label: string };
export type SourceKind = "material" | "artifact" | "attachment";
export type Source = { key: string; kind: SourceKind };
export type Link =
  | { source_key: string }
  | { node_key: string; output_key: string; approved_by?: string | null };
export type Field = {
  key: string;
  label: string;
  type: "text" | "number" | "boolean";
  required: boolean;
  min?: number | null;
  max?: number | null;
  max_length?: number;
};
export type Step = {
  key: string;
  kind: "agent" | "human_input" | "review";
  title: string;
  role_key?: string | null;
  instruction?: string;
  depends_on: string[];
  inputs: Record<string, Link>;
  output_key?: string | null;
  review_input_key?: string | null;
  fields?: Field[];
  final?: boolean;
  required_capability_ids?: string[];
  use_project_background?: boolean;
  use_shared_parameters?: boolean;
};
export type Definition = {
  schema_version: 1;
  roles: Role[];
  sources: Source[];
  nodes: Step[];
  distinct_roles: [string, string][];
};
export type Workflow = {
  id: string;
  title: string;
  draft_revision: number;
  definition: Definition;
  role_bindings: Record<string, string>;
  mapping: Record<string, string>;
  parent_conversation_id: string | null;
  template_version_id: string | null;
};
export type TemplateVersion = {
  id: string;
  version: number;
  definition: Definition;
};
export type Template = {
  id: string;
  title: string;
  draft_revision: number;
  versions: TemplateVersion[];
};
export type Binding = {
  kind: SourceKind;
  id: string;
  version?: string;
  scope?: Record<string, unknown>;
};
export type BoundInput = {
  kind: string;
  id: string;
  input_key: string;
  content_hash: string;
  artifact_id?: string | null;
  version?: number;
  node_key?: string;
};
export type Output = {
  id: string;
  title: string;
  version: number;
  content_hash: string;
  validation: Record<string, unknown>;
};
export type RunSummary = {
  id: string;
  status: string;
  revision: number;
  created_at: number;
  finished_at: number | null;
  predecessor_run_id: string | null;
  change_baseline_run_id?: string | null;
  template_version_id: string | null;
};
export type ChangePlan = {
  baseline_run_id: string;
  execution_mode: "full_rerun" | "affected_only";
  nodes: {
    key: string;
    status: "rerun" | "unchanged" | "needs_confirmation";
    execution?: "reuse" | "run";
    reuse_reason?: { code: string; message: string };
    reuse?: {
      baseline_run_id: string;
      node_run_id: string;
      origin_run_id: string;
      origin_node_run_id: string;
      artifact_id: string;
      content_hash: string;
    };
    reasons: {
      code: string;
      message: string;
      input_key?: string;
      upstream_node_key?: string;
    }[];
  }[];
  removed_node_keys: string[];
  inherited_source_keys?: string[];
};
export type RunNode = {
  key: string;
  title: string;
  kind: Step["kind"];
  status: string;
  revision: number;
  reason?: { code: string; message: string } | null;
  actor?: string;
  agent_version_id?: string;
  conversation_id: string;
  execution_id: string | null;
  reused_from?: {
    run_id: string;
    node_key: string;
    node_run_id: string;
    artifact_id: string;
  } | null;
  fields: Field[];
  inputs: BoundInput[];
  depends_on: string[];
  output?: Output;
  review_input_key?: string;
  available_actions: string[];
  submission: {
    action?: string;
    note?: string;
    target_node_key?: string;
    unresolved_items?: { key: string; reason: string }[];
    values?: Record<string, unknown>;
  } | null;
};
export type Run = RunSummary & {
  nodes: RunNode[];
  change_plan?: ChangePlan | null;
};
export type Preview = {
  valid: boolean;
  preview_hash: string | null;
  errors: { code: string; message: string; node_key?: string }[];
  warnings: { code: string; message: string; node_key?: string }[];
  change_plan?: ChangePlan | null;
  nodes: {
    key: string;
    conversation_id: string;
    agent_version_id: string | null;
  }[];
};
export const emptyDefinition: Definition = {
  schema_version: 1,
  roles: [],
  sources: [],
  nodes: [],
  distinct_roles: [],
};

export const labels: Record<string, string> = {
  pending: "等待上游",
  queued: "已排队",
  running: "运行中",
  succeeded: "已交付",
  failed: "执行失败",
  blocked: "需要处理",
  paused: "已暂停",
  awaiting_input: "等你填写",
  awaiting_review: "等你确认",
  needs_attention: "等待处理",
  cancelling: "正在收尾",
  cancelled: "已取消",
  completed: "已验收",
  changes_requested: "已退回",
  approve: "通过",
  accept_with_conditions: "带条件采纳",
  request_changes: "退回修订",
};
