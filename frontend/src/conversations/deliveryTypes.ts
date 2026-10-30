export type DeliveryVersion = {
  id: string;
  version: number;
  is_current: boolean;
  content: string;
  content_hash: string;
  input_refs: string[];
  stale_inputs: {
    artifact_id: string;
    version: number;
    latest_version: number | null;
  }[];
  validation: Record<string, unknown>;
};
export type DeliveryHistory = {
  step_id: string;
  versions: DeliveryVersion[];
  drafts: {
    attempt_id: string;
    number: number;
    status: string;
    content: string;
    publishable: boolean;
  }[];
  input_bindings: Record<string, unknown>;
};
export type ReviewNote = {
  id: string;
  source_message_id: string;
  source_version: number | null;
  target_name: string;
  target_step_id: string | null;
  delivered_step_id: string | null;
  body: string;
  status: string;
  created_at: number;
  delivered_at: number | null;
};
