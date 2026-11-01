import type { Conversation } from "../conversations/types";
export type Project = {
  id: string;
  title: string;
  background: string;
  revision: number;
  archived: boolean;
  task_count: number;
  stages: Record<string, number>;
  created_at: number;
  updated_at: number;
};
export type TaskAncestor = {
  issue_id?: string;
  id: string;
  title: string;
  task_code: string;
  project_id: string | null;
  archived: boolean;
  deleted_at: number | null;
};
export type TaskNavigationData = {
  project: Project | null;
  ancestors: TaskAncestor[];
  children: Conversation[];
  dependencies: Conversation[];
};
export type SearchPage = {
  items: Conversation[];
  total: number;
  offset: number;
  limit: number;
  ancestors: TaskAncestor[];
};
export function changeProject(projectId: string | null, view = "tasks") {
  window.dispatchEvent(
    new CustomEvent("workbench-project-view", {
      detail: { projectId: projectId ?? "unassigned", view },
    }),
  );
}
export function openExperiment(kind: string, id: string) {
  window.dispatchEvent(
    new CustomEvent("workbench-experiment", { detail: { kind, id } }),
  );
}
