export type MemoryEntry = {
  id: string;
  text: string;
  kind:
    "user_given" | "calculation" | "agent_opinion" | "assumption" | "decision";
  status: "valid" | "unverified" | "disputed" | "rejected" | "superseded";
  scope: "task" | "branch";
  branch_id: string | null;
  sources: string[];
  supersedes: string | null;
  basis: string;
  valid_until?: number | null;
  applicability?: string;
};
export type TaskMemory = {
  epoch: number;
  revision: number;
  expires_at: number;
  history_floor: number;
  document: {
    entries?: MemoryEntry[];
    requirements?: {
      id: string;
      kind: string;
      text: string;
      sources: string[];
    }[];
    artifacts?: {
      id: string;
      version: number;
      title: string;
      scope: string;
      status: string;
    }[];
  };
  revisions: {
    revision: number;
    reason: string;
    created_at: number;
    cleared: boolean;
  }[];
  source_count: number;
  strategy: string;
  consolidation_calls: number;
};
export const memoryKinds = {
  user_given: "用户提供",
  calculation: "计算结果",
  agent_opinion: "智能体意见",
  assumption: "待验证假设",
  decision: "决策",
};
export const memoryStatuses = {
  valid: "用户确认有效",
  unverified: "未验证",
  disputed: "有分歧",
  rejected: "已否决",
  superseded: "已取代",
};
