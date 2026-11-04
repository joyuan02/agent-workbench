import { useState } from "react";
import { useQuery } from "../hooks";
import { downloadArtifact } from "../api";
import type { Artifact } from "../types";
import { Modal, DateText, ErrorNote, Markdown } from "../components/ui";
import { DeliveryResources } from "../resources/DeliveryResources";
export function TaskArtifacts({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const [all, setAll] = useState(false);
  const work = useQuery<{ data: { adopted_artifact_id: string | null } }>(
    `/assurance/conversations/${id}/notebook`,
  );
  const adopted = useQuery<Artifact>(
    work.data?.data.adopted_artifact_id
      ? `/artifacts/${work.data.data.adopted_artifact_id}`
      : null,
  );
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
      {adopted.data && (
        <section className="work-entry">
          <h3>已采纳定稿</h3>
          <strong>{adopted.data.title}</strong>
          <details>
            <summary>查看定稿正文</summary>
            <Markdown content={adopted.data.content ?? ""} />
          </details>
          <button
            className="button secondary"
            onClick={() =>
              void downloadArtifact(adopted.data!.id).catch((e) =>
                setError(e.message),
              )
            }
          >
            下载定稿
          </button>
        </section>
      )}
      <p className="muted">
        下面保留各轮生成成果；采纳状态与模型生成分别记录。
      </p>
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
