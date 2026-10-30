import { useRef, useState } from "react";
import { RotateCcw } from "lucide-react";
import { post, request } from "../api";
import { useQuery } from "../hooks";
import { taskStages } from "./taskStages";
import { ErrorNote, Loading, Modal } from "../components/ui";
import type { Conversation } from "./types";

type Preview = {
  task_code: string;
  title: string;
  stage: string;
  revision: number;
  deleted: boolean;
  scope_hash: string;
  children: { issue_id: string; task_code: string; title: string }[];
};
export function TaskDeleteDialog({
  task,
  onClose,
  onDeleted,
}: {
  task: Conversation;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const preview = useQuery<Preview>(
    "/conversations/" + task.id + "/deletion-preview",
  );
  const [cascade, setCascade] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const pending = useRef<{ key: string; body: string } | undefined>(undefined);
  const remove = async () => {
    if (!preview.data) return;
    const body = JSON.stringify({
      expected_revision: preview.data.revision,
      include_children: cascade,
      scope_hash: preview.data.scope_hash,
    });
    if (pending.current?.body !== body)
      pending.current = { key: crypto.randomUUID(), body };
    setBusy(true);
    setError(undefined);
    try {
      await request("/conversations/" + task.id, {
        method: "DELETE",
        body,
        headers: { "Idempotency-Key": pending.current.key },
      });
      onDeleted();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除失败");
      // Keep the same key after a lost response; refreshing the scope changes it only if needed.
      preview.refresh();
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="删除任务"
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <ErrorNote message={preview.error || error} />
      {!preview.data ? (
        <Loading />
      ) : (
        <>
          <p className="delete-task-title">
            <code>{preview.data.task_code}</code> {preview.data.title}
          </p>
          <p className="muted">
            当前阶段：
            {taskStages.find((stage) => stage.id === preview.data!.stage)
              ?.label ?? preview.data.stage}
          </p>
          <p className="muted">
            删除后停止调度，未完成的运行会被取消。对话、成果和运行历史保留，可在“已删除”中恢复。
          </p>
          {preview.data.children.length > 0 && (
            <div className="delete-task-children">
              <label>
                <input
                  type="checkbox"
                  checked={cascade}
                  disabled={busy}
                  onChange={(e) => setCascade(e.target.checked)}
                />
                同时删除全部子任务（{preview.data.children.length}）
              </label>
              <small>
                {cascade
                  ? "包含下列任务；恢复时需要分别恢复。"
                  : "仅删除当前任务，直接子任务将成为独立任务。"}
              </small>
              <ul>
                {preview.data.children.map((child) => (
                  <li key={child.issue_id}>
                    <code>{child.task_code}</code> {child.title}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div className="modal-actions">
            <button
              className="button secondary"
              disabled={busy}
              onClick={onClose}
            >
              取消
            </button>
            <button
              className="button danger"
              disabled={busy || preview.data.deleted}
              onClick={() => void remove()}
            >
              {busy ? "删除中…" : "删除任务"}
            </button>
          </div>
        </>
      )}
    </Modal>
  );
}
export function TaskRestoreButton({
  task,
  onRestored,
}: {
  task: Conversation;
  onRestored: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const pending = useRef<{ body: string; key: string } | undefined>(undefined);
  return (
    <div className="task-restore">
      <button
        className="button secondary"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setError(undefined);
          const body = JSON.stringify({ expected_revision: task.revision });
          if (pending.current?.body !== body)
            pending.current = { body, key: crypto.randomUUID() };
          void post(
            "/conversations/" + task.id + "/restore",
            JSON.parse(body),
            { "Idempotency-Key": pending.current.key },
          )
            .then(onRestored)
            .catch((cause) =>
              setError(cause instanceof Error ? cause.message : "恢复失败"),
            )
            .finally(() => setBusy(false));
        }}
      >
        <RotateCcw size={14} />
        {busy ? "恢复中…" : "恢复任务"}
      </button>
      <ErrorNote message={error} />
    </div>
  );
}
