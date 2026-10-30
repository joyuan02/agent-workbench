export type Capability = {
  id: string;
  version: string;
  name: string;
  description: string;
  category: string;
  enabled: boolean;
  available: boolean;
  revision: number;
  effect: "pure" | "read" | "write";
  requires: string[];
  resource_kind?: string | null;
  tool: { name: string; parameters: JsonSchema };
  implementations: { version: string; provider_id: string }[];
};
export type ExecutionOptions = {
  channel_id?: string | null;
  model?: string | null;
  max_output_tokens?: number | null;
  add_skill_ids?: string[];
  exclude_skill_ids?: string[];
  capability_ids?: string[] | null;
};
export type TaskStep = {
  required_capability_ids?: string[];
  context_policy?: import("../resources/types").ContextPolicy | null;
  key: string;
  agent_id: string;
  instruction: string;
  depends_on: string[];
  input_step_keys: string[];
};
export type JsonSchema = {
  type?: string;
  title?: string;
  description?: string;
  enum?: (string | number)[];
  default?: unknown;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  required?: string[];
  properties?: Record<string, JsonSchema>;
};
export type Adapter = {
  controls?: Record<string, boolean | null>;
  id: string;
  version: string;
  name: string;
  kind: string;
  protocols?: string[];
  config_schema: JsonSchema;
};
export type RuntimeAdapters = {
  model_transports: Adapter[];
  execution_drivers: Adapter[];
  connection_kinds: string[];
};
