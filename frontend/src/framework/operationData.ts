import { isRecord, isUuid } from "./NavigationContext";

export type NavigationCard = {
  id: "destination";
  title: string;
  description: string;
};

export function readNavigationCards(value: unknown): NavigationCard[] | null {
  if (!Array.isArray(value) || value.length !== 1) return null;
  const card: unknown = value[0];
  if (
    !isRecord(card) ||
    !Object.keys(card).every((key) =>
      ["id", "title", "description"].includes(key),
    ) ||
    card.id !== "destination" ||
    typeof card.title !== "string" ||
    !card.title.trim() ||
    card.title.length > 200 ||
    typeof card.description !== "string" ||
    card.description.length > 1000
  )
    return null;
  return [
    { id: "destination", title: card.title, description: card.description },
  ];
}

export type CapabilityOperation = {
  id: string;
  run_id: string;
  step_id: string | null;
  attempt_id: string | null;
  message_id: string | null;
  capability_id: string;
  status: string;
  created_at: number | null;
  snapshot: { name: string; version: string; reconcilable: boolean };
  result: Record<string, unknown>;
  navigation_cards: unknown;
  navigation_status: "ready" | "unavailable" | null;
  navigation_reason: string | null;
};

export function readCapabilityOperations(value: unknown, runId: string) {
  if (!Array.isArray(value))
    throw new Error("功能调用数据格式无效，请刷新后重试");
  const operations: CapabilityOperation[] = [];
  const seen = new Set<string>();
  let invalidCount = 0;
  for (const item of value) {
    if (
      !isRecord(item) ||
      !isUuid(item.id) ||
      item.run_id !== runId ||
      typeof item.capability_id !== "string" ||
      typeof item.status !== "string" ||
      (item.step_id != null && !isUuid(item.step_id)) ||
      (item.attempt_id != null && !isUuid(item.attempt_id)) ||
      (item.message_id != null && !isUuid(item.message_id))
    ) {
      invalidCount += 1;
      continue;
    }
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    const snapshot = isRecord(item.snapshot) ? item.snapshot : {};
    operations.push({
      id: item.id,
      run_id: runId,
      step_id: isUuid(item.step_id) ? item.step_id : null,
      attempt_id: isUuid(item.attempt_id) ? item.attempt_id : null,
      message_id: isUuid(item.message_id) ? item.message_id : null,
      capability_id: item.capability_id,
      status: item.status,
      created_at:
        typeof item.created_at === "number" && Number.isFinite(item.created_at)
          ? item.created_at
          : null,
      snapshot: {
        name: typeof snapshot.name === "string" ? snapshot.name : "功能调用",
        version:
          typeof snapshot.version === "string" ? snapshot.version : "未知",
        reconcilable: snapshot.reconcilable === true,
      },
      result: isRecord(item.result) ? item.result : {},
      navigation_cards: item.navigation_cards,
      navigation_status:
        item.navigation_status === "ready" ||
        item.navigation_status === "unavailable"
          ? item.navigation_status
          : item.navigation_status == null
            ? null
            : "unavailable",
      navigation_reason:
        typeof item.navigation_reason === "string"
          ? item.navigation_reason
          : null,
    });
  }
  return { operations, invalidCount };
}

export function isNavigationOperation(operation: CapabilityOperation) {
  return (
    operation.capability_id === "platform_navigate" &&
    operation.status === "applied"
  );
}
