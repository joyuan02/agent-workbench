import { createContext, useContext } from "react";

export const settingsTabs = [
  "general",
  "permissions",
  "capabilities",
  "services",
  "evaluation",
  "scenarios",
  "pending",
  "audit",
] as const;
export type SettingsTab = (typeof settingsTabs)[number];
const pages = [
  "workspace",
  "private",
  "agents",
  "skills",
  "channels",
  "runs",
  ...settingsTabs,
] as const;
export type NavigationPage = (typeof pages)[number];
export type NavigationDestination =
  | { kind: "page"; page: NavigationPage }
  | {
      kind: "task";
      conversation_id: string;
      conversation_kind: "workspace" | "private";
      run_id?: string;
      step_id?: string;
    }
  | { kind: "configuration"; section: "permissions"; agent_id: string }
  | { kind: "configuration"; section: "capabilities"; capability_id: string };

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function onlyKeys(value: Record<string, unknown>, keys: string[]) {
  return Object.keys(value).every((key) => keys.includes(key));
}
export function isUuid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
      value,
    )
  );
}
export function parseDestination(value: unknown): NavigationDestination {
  if (isRecord(value)) {
    if (
      value.kind === "page" &&
      onlyKeys(value, ["kind", "page"]) &&
      typeof value.page === "string" &&
      pages.some((page) => page === value.page)
    )
      return value as NavigationDestination;
    if (
      value.kind === "task" &&
      onlyKeys(value, [
        "kind",
        "conversation_id",
        "conversation_kind",
        "run_id",
        "step_id",
      ]) &&
      isUuid(value.conversation_id) &&
      (value.conversation_kind === "workspace" ||
        value.conversation_kind === "private") &&
      (!Object.hasOwn(value, "run_id") || isUuid(value.run_id)) &&
      (!Object.hasOwn(value, "step_id") ||
        (isUuid(value.step_id) && isUuid(value.run_id)))
    )
      return value as NavigationDestination;
    if (
      value.kind === "configuration" &&
      value.section === "permissions" &&
      onlyKeys(value, ["kind", "section", "agent_id"]) &&
      isUuid(value.agent_id)
    )
      return value as NavigationDestination;
    if (
      value.kind === "configuration" &&
      value.section === "capabilities" &&
      onlyKeys(value, ["kind", "section", "capability_id"]) &&
      typeof value.capability_id === "string" &&
      /^[a-z0-9._]{1,50}$/.test(value.capability_id)
    )
      return value as NavigationDestination;
  }
  throw new Error("导航目标格式无效，请刷新后重试");
}
export function parseNavigationResponse(value: unknown): NavigationDestination {
  if (
    !isRecord(value) ||
    !onlyKeys(value, ["destination"]) ||
    !Object.hasOwn(value, "destination")
  )
    throw new Error("导航响应格式无效，请刷新后重试");
  return parseDestination(value.destination);
}

export const NavigationContext = createContext<{
  navigate: (destination: unknown) => void;
  revision: number;
} | null>(null);
export const useNavigation = () => useContext(NavigationContext);
