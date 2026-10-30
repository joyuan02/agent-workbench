import { useState } from "react";
import { post } from "../api";
import { DateText, ErrorNote } from "../components/ui";
import type { ReviewNote } from "./deliveryTypes";
const labels: Record<string, string> = {
  queued: "已排队",
  delivered: "输入已投递",
  cancelled: "已取消",
  unavailable: "原步骤已结束，未投递",
};
export function NoteReceipts({
  notes,
  conversationId,
  onChanged,
  readOnly,
}: {
  notes: ReviewNote[];
  conversationId: string;
  onChanged: () => void;
  readOnly: boolean;
}) {
  const [error, setError] = useState<string>(),
    [busy, setBusy] = useState(false);
  const cancel = async (id: string) => {
    setBusy(true);
    setError(undefined);
    try {
      await post(
        "/conversations/" + conversationId + "/notes/" + id + "/cancel",
        {},
      );
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "取消失败");
    } finally {
      setBusy(false);
    }
  };
  return notes.length ? (
    <div className="note-receipts">
      {notes.map((n) => (
        <details key={n.id}>
          <summary>
            意见 → {n.target_name} · {labels[n.status] ?? n.status} ·{" "}
            <DateText value={n.delivered_at ?? n.created_at} />
          </summary>
          <p>{n.body}</p>
          <small>
            {n.delivered_step_id
              ? "已写入该步骤的固定输入；不代表模型已采纳。"
              : n.status === "queued"
                ? n.target_step_id
                  ? "等待指定步骤启动。"
                  : "等待该智能体在本任务中下一次新执行。"
                : "未投递。"}
          </small>
          {!readOnly && ["queued", "unavailable"].includes(n.status) && (
            <button disabled={busy} onClick={() => void cancel(n.id)}>
              取消转交
            </button>
          )}
        </details>
      ))}
      <ErrorNote message={error} />
    </div>
  ) : null;
}
