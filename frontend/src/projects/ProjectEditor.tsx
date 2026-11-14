import { useEffect, useState } from "react";
import { patch, post, request } from "../api";
import { ErrorNote, Field, Modal } from "../components/ui";
import type { Project } from "./types";

export function ProjectEditor({
  project,
  onClose,
  onSaved,
}: {
  project?: Project;
  onClose: () => void;
  onSaved: (project: Project) => void;
}) {
  const [title, setTitle] = useState(project?.title ?? "");
  const [background, setBackground] = useState(project?.background ?? "");
  const [archived, setArchived] = useState(project?.archived ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  return (
    <Modal title={project ? "编辑项目" : "新建项目"} onClose={onClose} wide>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(undefined);
          try {
            const values = { title: title.trim(), background };
            const result = project
              ? await patch<Project>("/projects/" + project.id, {
                  ...values,
                  archived,
                  expected_revision: project.revision,
                })
              : await post<Project>("/projects", values);
            onSaved(result);
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : "保存失败");
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field
          label="项目名称"
          help="用于任务与实验归类。任务仍保留原有 MAC 编号。"
        >
          <input
            required
            maxLength={200}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        <Field
          label="项目背景"
          help="共同目标、资料说明和约定。任务勾选使用后，执行时固定背景版本；项目归类本身不授予其他任务或私聊的读取权限。"
        >
          <textarea
            rows={7}
            maxLength={10000}
            value={background}
            onChange={(e) => setBackground(e.target.value)}
          />
        </Field>
        {project && (
          <label className="check-row">
            <input
              type="checkbox"
              checked={archived}
              onChange={(e) => setArchived(e.target.checked)}
            />
            归档项目（任务与历史保留，不自动停止任务）
          </label>
        )}
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button className="button secondary" type="button" onClick={onClose}>
            取消
          </button>
          <button className="button primary" disabled={busy || !title.trim()}>
            {busy ? "保存中…" : "保存项目"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export function ProjectMoveDialog({
  tasks,
  projects,
  onClose,
  onSaved,
}: {
  tasks: { id: string; title: string; project_id?: string | null }[];
  projects: Project[];
  onClose: () => void;
  onSaved: (projectId: string | null) => void;
}) {
  const [target, setTarget] = useState("");
  const [children, setChildren] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [preview, setPreview] = useState<{
    hash: string;
    count: number;
    items: {
      id: string;
      title: string;
      task_code: string;
      archived: boolean;
      deleted_at: number | null;
    }[];
  }>();
  const [previewRevision, setPreviewRevision] = useState(0);
  const previewBody = JSON.stringify({
    project_id: target || null,
    conversation_ids: tasks.map((t) => t.id),
    expected_projects: Object.fromEntries(
      tasks.map((t) => [t.id, t.project_id ?? null]),
    ),
    include_children: children,
  });
  useEffect(() => {
    const controller = new AbortController();
    setPreview(undefined);
    void request<typeof preview>("/project-task-moves/preview", {
      method: "POST",
      body: previewBody,
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setPreview(value);
      })
      .catch((cause) => {
        if (!controller.signal.aborted)
          setError(cause instanceof Error ? cause.message : "无法读取移动范围");
      });
    return () => controller.abort();
  }, [previewBody, previewRevision]);
  return (
    <Modal
      title={
        tasks.length > 1 ? `批量归类 ${tasks.length} 个任务` : "移动任务到项目"
      }
      onClose={onClose}
    >
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(undefined);
          try {
            if (!preview) throw new Error("请等待移动范围核对完成");
            const result = await post<{ project_id: string | null }>(
              "/project-task-moves",
              {
                expected_preview_hash: preview.hash,
                project_id: target || null,
                conversation_ids: tasks.map((t) => t.id),
                expected_projects: Object.fromEntries(
                  tasks.map((t) => [t.id, t.project_id ?? null]),
                ),
                include_children: children,
              },
            );
            onSaved(result.project_id);
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : "移动失败");
            setPreviewRevision((v) => v + 1);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field label="目标项目">
          <select
            value={target}
            onChange={(e) => {
              setTarget(e.target.value);
              setError(undefined);
            }}
          >
            <option value="">未归类</option>
            {projects
              .filter((p) => !p.archived)
              .map((p) => (
                <option value={p.id} key={p.id}>
                  {p.title}
                </option>
              ))}
          </select>
        </Field>
        <label className="check-row">
          <input
            type="checkbox"
            checked={children}
            onChange={(e) => {
              setChildren(e.target.checked);
              setError(undefined);
            }}
          />
          同时移动全部子任务
        </label>
        <p className="muted">
          {tasks.map((t) => t.title).join("、")}
          。父子任务保持同一项目；运行中的输入快照保持原版本。
        </p>
        <ErrorNote message={error} />
        {preview ? (
          <details>
            <summary>
              将移动 {preview.count} 个任务（含所选范围内的归档或已删除历史）
            </summary>
            {preview.items.map((item) => (
              <p key={item.id}>
                <code>{item.task_code}</code> {item.title}
                {item.archived ? " · 已归档" : ""}
                {item.deleted_at ? " · 已删除" : ""}
              </p>
            ))}
          </details>
        ) : (
          !error && <p className="muted">正在核对任务关系与移动范围…</p>
        )}
        <button
          type="button"
          className="text-button"
          onClick={() => {
            setError(undefined);
            setPreviewRevision((v) => v + 1);
          }}
        >
          刷新移动预览
        </button>
        <div className="modal-actions">
          <button className="button secondary" type="button" onClick={onClose}>
            取消
          </button>
          <button className="button primary" disabled={busy || !preview}>
            {busy ? "移动中…" : "确认移动"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
