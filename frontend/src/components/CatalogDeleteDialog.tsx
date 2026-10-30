import { useEffect, useState } from "react";
import { ApiError, request } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Loading, Modal } from "./ui";

type Usage = {
  id: string;
  name: string;
  revision: number;
  impact_hash: string;
  agents: { id: string; name: string; revision: number }[];
  workspaces?: number;
  private_sessions?: number;
};

export function CatalogDeleteDialog({
  kind,
  id,
  onClose,
  onDeleted,
}: {
  kind: "agents" | "skills";
  id: string;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const usage = useQuery<Usage>("/" + kind + "/" + id + "/usage");
  const [detach, setDetach] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const value = usage.data;
  useEffect(() => setDetach(false), [value?.impact_hash]);
  const remove = async () => {
    if (!value || busy) return;
    setBusy(true);
    setError(undefined);
    try {
      await request("/" + kind + "/" + id, {
        method: "DELETE",
        body: JSON.stringify({
          expected_revision: value.revision,
          impact_hash: value.impact_hash,
          detach,
        }),
      });
      onDeleted();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除失败");
      if (cause instanceof ApiError && cause.status === 409) usage.refresh();
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={kind === "agents" ? "删除智能体" : "删除 Skill"}
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <ErrorNote message={usage.error || error} />
      {!value && !usage.error && <Loading />}
      {value && (
        <>
          <p className="catalog-delete-name">确定删除「{value.name}」？</p>
          {kind === "agents" ? (
            <p className="catalog-help">
              该智能体会从库中移除，并退出 {value.workspaces ?? 0} 个工作区和{" "}
              {value.private_sessions ?? 0}{" "}
              段私聊的成员列表。历史消息和已提交任务保留；该智能体的管理权限会撤回。
            </p>
          ) : (
            <>
              <p className="catalog-help">
                删除后不能用于新的绑定。历史任务保留原始 Skill
                内容；重新导入相同包可恢复到库中。
              </p>
              {value.agents.length > 0 && (
                <>
                  <p>正在被 {value.agents.length} 个智能体使用：</p>
                  <ul className="catalog-usage-list">
                    {value.agents.map((a) => (
                      <li key={a.id}>
                        {a.name} · v{a.revision}
                      </li>
                    ))}
                  </ul>
                  <label className="catalog-detach">
                    <input
                      type="checkbox"
                      checked={detach}
                      onChange={(e) => setDetach(e.target.checked)}
                      disabled={busy}
                    />
                    从这些智能体解绑并发布新版本
                  </label>
                </>
              )}
            </>
          )}
        </>
      )}
      <div className="modal-actions">
        <button className="button secondary" disabled={busy} onClick={onClose}>
          取消
        </button>
        <button
          className="button danger"
          disabled={
            busy ||
            !value ||
            (kind === "skills" && value.agents.length > 0 && !detach)
          }
          onClick={() => void remove()}
        >
          {busy ? "正在删除…" : "确认删除"}
        </button>
      </div>
    </Modal>
  );
}
