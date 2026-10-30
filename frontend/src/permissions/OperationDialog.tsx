import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { DateText, ErrorNote, Loading, Modal } from "../components/ui";
import { ChangePreview } from "./ChangePreview";
import { toolLabels, type Operation } from "./types";

export function OperationDialog({
  id,
  onClose,
  onChanged,
}: {
  id: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const detail = useQuery<Operation>("/permissions/operations/" + id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const act = async (decision: "approve" | "reject") => {
    if (!detail.data) return;
    setBusy(true);
    setError(undefined);
    try {
      const result = await post<Operation>(
        "/permissions/operations/" + id + "/decision",
        { decision, expected_digest: detail.data.digest },
      );
      onChanged();
      detail.refresh();
      if (result.status === "applied" || result.status === "rejected")
        onClose();
      else
        setError(
          result.result.message || "此次变更未执行，请检查状态后重新提出。",
        );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  const value = detail.data;
  return (
    <Modal
      title={value ? toolLabels[value.tool_name] || "平台操作" : "查看变更"}
      onClose={() => {
        if (!busy) onClose();
      }}
      wide
    >
      {!value ? (
        <Loading />
      ) : (
        <>
          <p>
            {value.agent_name}
            {value.conversation_title ? " · " + value.conversation_title : ""}
          </p>
          {value.plan?.reason && (
            <p className="access-reason">{value.plan.reason}</p>
          )}
          {value.plan?.changes?.map((change, index) => (
            <ChangePreview key={change.agent_id || index} change={change} />
          ))}
          {value.status === "pending" && (
            <p className="notice">
              确认后执行上述整组变更。目标版本或授权发生冲突时会停止；确认有效期至{" "}
              <DateText value={value.expires_at} />。
            </p>
          )}
          {value.result.message && value.status !== "pending" && (
            <p className="notice">{value.result.message}</p>
          )}
          <ErrorNote message={error || detail.error} />
          <div className="modal-actions">
            {value.status === "pending" ? (
              <>
                <button
                  className="button secondary"
                  disabled={busy}
                  onClick={() => void act("reject")}
                >
                  拒绝本次变更
                </button>
                <button
                  className="button primary"
                  disabled={busy}
                  onClick={() => void act("approve")}
                >
                  {busy ? "处理中…" : "确认执行"}
                </button>
              </>
            ) : (
              <button className="button secondary" onClick={onClose}>
                关闭
              </button>
            )}
          </div>
        </>
      )}
      {!value && <ErrorNote message={detail.error} />}
    </Modal>
  );
}
