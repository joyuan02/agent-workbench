import { useState } from "react";
import { FolderOpen, MoveRight } from "lucide-react";
import { useQuery } from "../hooks";
import { ErrorNote, Markdown } from "../components/ui";
import type { Conversation, TaskLocation } from "../conversations/types";
import { ProjectMoveDialog } from "./ProjectEditor";
import { changeProject, type Project, type TaskNavigationData } from "./types";

export function TaskNavigation({
  task,
  onOpenTask,
  onChanged,
}: {
  task: Conversation;
  onOpenTask: (location: TaskLocation) => void;
  onChanged: () => void;
}) {
  const nav = useQuery<TaskNavigationData>(
    "/conversations/" + task.id + "/navigation",
    5000,
  );
  const projects = useQuery<Project[]>("/projects", 5000);
  const [moving, setMoving] = useState(false);
  return (
    <div className="task-navigation-shell">
      <nav className="task-breadcrumb" aria-label="任务路径">
        <button onClick={() => changeProject(task.project_id ?? null)}>
          <FolderOpen size={14} />
          {nav.data?.project?.title ?? "未归类"}
        </button>
        {nav.data?.ancestors.map((a) => (
          <span key={a.id}>
            <span className="breadcrumb-separator">›</span>
            <button
              onClick={() =>
                onOpenTask({ kind: "workspace", conversation_id: a.id })
              }
              title={a.title}
            >
              {a.task_code} {a.title}
              {a.archived ? " · 已归档" : a.deleted_at ? " · 已删除" : ""}
            </button>
          </span>
        ))}
        <span className="breadcrumb-separator">›</span>
        <span aria-current="page">{task.task_code ?? "当前任务"}</span>
        {!!nav.data?.children.length && task.project_id && !task.deleted_at && (
          <button
            onClick={() =>
              window.dispatchEvent(
                new CustomEvent("workbench-project-view", {
                  detail: {
                    projectId: task.project_id,
                    view: "workflows",
                    parentConversationId: task.id,
                  },
                }),
              )
            }
          >
            工作流
          </button>
        )}
        {!task.deleted_at && (
          <button
            className="breadcrumb-move"
            title="移动任务到项目"
            aria-label="移动任务到项目"
            onClick={() => {
              projects.refresh();
              setMoving(true);
            }}
          >
            <MoveRight size={15} />
          </button>
        )}
      </nav>
      {nav.data?.project?.background && (
        <details className="project-background">
          <summary>
            项目背景 · {nav.data.project.title} · v{nav.data.project.revision}
            <span className="quiet-tag">
              {task.use_project_background ? "新执行采用快照" : "未作为输入"}
            </span>
          </summary>
          <Markdown content={nav.data.project.background} />
          <p className="muted">
            这里是项目当前版本；已提交执行使用当时固定的背景快照。在任务编辑中选择是否使用。
          </p>
        </details>
      )}
      <ErrorNote message={nav.error} />
      {moving && (
        <ProjectMoveDialog
          tasks={[task]}
          projects={projects.data ?? []}
          onClose={() => setMoving(false)}
          onSaved={(projectId) => {
            setMoving(false);
            nav.refresh();
            onChanged();
            window.dispatchEvent(
              new CustomEvent("workbench-project-refresh", {
                detail: { movedConversationId: task.id, projectId },
              }),
            );
          }}
        />
      )}
    </div>
  );
}
