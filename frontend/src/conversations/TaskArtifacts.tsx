import { useState } from "react";
import { useQuery } from "../hooks";
import { downloadArtifact } from "../api";
import type { Artifact } from "../types";
import { Modal, DateText, ErrorNote } from "../components/ui";
import { DeliveryResources } from "../resources/DeliveryResources";
export function TaskArtifacts({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const [all, setAll] = useState(false);
  const query = useQuery<
    (Artifact & {
      version: number;
      is_current: boolean;
      stale_inputs: unknown[];
      current_round: boolean;
    })[]
  >("/conversations/" + id + "/artifacts?current=" + !all);
  const [error, setError] = useState<string>();
  return (
    <Modal title="任务成果" onClose={onClose} wide>
      <label className="inline-check">
        <input
          type="checkbox"
          checked={all}
          onChange={(e) => setAll(e.target.checked)}
        />
        显示历史版本
      </label>
      <ErrorNote message={query.error || error} />
      {query.data?.map((a) => (
        <section key={a.id} className="memory-entry">
          <strong>{a.title}</strong>
          <small>
            {a.current_round ? "当前轮次" : "历史轮次"} · v{a.version} ·{" "}
            {a.is_current ? "当前版本" : "历史版本"} ·{" "}
            <DateText value={a.created_at} />
            {a.stale_inputs.length ? " · 上游已更新" : ""}
          </small>
          <p className="muted">
            已提交 ·{" "}
            {a.validation.semantic_review === "not_verified"
              ? "内容待审查"
              : "已记录审查"}{" "}
            · {a.content_hash.slice(0, 12)}
          </p>
          <button
            className="button secondary"
            onClick={() =>
              void downloadArtifact(a.id).catch((e) => setError(e.message))
            }
          >
            下载完整正文
          </button>
          <DeliveryResources artifactId={a.id} />
        </section>
      ))}
      {query.data?.length === 0 && <p className="muted">尚未交付成果</p>}
    </Modal>
  );
}
