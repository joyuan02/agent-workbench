import { useState } from "react";
import { post, request } from "../api";
import { ErrorNote } from "../components/ui";
type Preview = {
  inventory_hash: string;
  candidates: { key: string; bytes: number }[];
  bytes: number;
  retained: number;
  minimum_age_days: number;
};
export function StorageCleanup() {
  const [preview, setPreview] = useState<Preview>();
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const run = async (remove: boolean) => {
    setBusy(true);
    setError(undefined);
    try {
      if (remove && preview) {
        const result = await post<{ removed: number }>("/storage/cleanup", {
          inventory_hash: preview.inventory_hash,
        });
        setMessage(`已清理 ${result.removed} 个文件`);
        setPreview(undefined);
      } else {
        setPreview(await request<Preview>("/storage/cleanup-preview"));
        setMessage("");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "清理失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <details className="advanced">
      <summary>文件保留与清理</summary>
      <p className="muted">
        仅清理超过七天且所有持久记录均未引用的内容文件。任务原文、历史成果、日志和冻结输入会保留。
      </p>
      <ErrorNote message={error} />
      <button
        className="button secondary"
        disabled={busy}
        onClick={() => void run(false)}
      >
        预览可清理文件
      </button>
      {preview && (
        <>
          <p>
            {preview.candidates.length} 个文件 ·{" "}
            {Math.round(preview.bytes / 1024)} KiB
          </p>
          {preview.candidates.length > 0 && (
            <button
              className="button danger"
              disabled={busy}
              onClick={() => void run(true)}
            >
              清理这批文件
            </button>
          )}
        </>
      )}
      {message && <p role="status">{message}</p>}
    </details>
  );
}
