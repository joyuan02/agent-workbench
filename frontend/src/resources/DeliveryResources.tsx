import { useState } from "react";
import { downloadExport } from "../api";
import { useQuery } from "../hooks";
import { DateText, ErrorNote, Modal } from "../components/ui";

type Citation = {
  source_id: string;
  title?: string;
  url?: string;
  kind?: string;
  read_status?: string;
};
function Source({ id, onClose }: { id: string; onClose: () => void }) {
  const source = useQuery<{
    title: string;
    url: string;
    kind: string;
    content: string;
    hash: string;
    created_at: number;
  }>("/web-sources/" + id.replace(/^web:/, ""));
  return (
    <Modal title={source.data?.title ?? "网页快照"} onClose={onClose} wide>
      <ErrorNote message={source.error} />
      {source.data && (
        <>
          <a href={source.data.url} target="_blank" rel="noreferrer">
            {source.data.url}
          </a>
          <p className="muted">
            {source.data.kind === "page" ? "已提取正文" : "搜索摘要"} ·{" "}
            <DateText value={source.data.created_at} /> ·{" "}
            {source.data.hash.slice(0, 12)}
          </p>
          <pre className="json-view">{source.data.content}</pre>
        </>
      )}
    </Modal>
  );
}
export function DeliveryResources({ artifactId }: { artifactId: string }) {
  const artifact = useQuery<{
    validation: {
      files?: { path: string; file_hash: string }[];
      web_citations?: Citation[];
      execution_evidence?: Record<string, unknown>;
      workspace_commands?: unknown[];
    };
  }>("/artifacts/" + artifactId);
  const [source, setSource] = useState<string>();
  const [error, setError] = useState<string>();
  const validation = artifact.data?.validation;
  return (
    <>
      <ErrorNote message={error} />
      {validation?.files?.length ? (
        <details className="advanced" open>
          <summary>导出文件 · {validation.files.length}</summary>
          {validation.files.map((f, index) => (
            <p key={f.path}>
              <button
                className="delivery-open"
                onClick={() =>
                  void downloadExport(artifactId, index, f.path).catch((e) =>
                    setError(e.message),
                  )
                }
              >
                {f.path}
              </button>{" "}
              <small>{f.file_hash.slice(0, 12)}</small>
            </p>
          ))}
        </details>
      ) : null}
      {validation?.web_citations?.length ? (
        <details className="advanced">
          <summary>网页证据 · {validation.web_citations.length}</summary>
          {validation.web_citations.map((c) => (
            <p key={c.source_id}>
              <button
                className="delivery-open"
                onClick={() => setSource(c.source_id)}
              >
                {c.title || c.url || c.source_id}
              </button>{" "}
              <small>{c.read_status}</small>
            </p>
          ))}
        </details>
      ) : null}
      {validation?.execution_evidence &&
        Object.keys(validation.execution_evidence).length > 0 && (
          <details className="advanced">
            <summary>执行与验证回执</summary>
            <pre className="json-view">
              {JSON.stringify(validation.execution_evidence, null, 2)}
            </pre>
          </details>
        )}
      {validation?.workspace_commands?.length ? (
        <details className="advanced">
          <summary>命令及版本验证记录</summary>
          <pre className="json-view">
            {JSON.stringify(validation.workspace_commands, null, 2)}
          </pre>
        </details>
      ) : null}
      {source && <Source id={source} onClose={() => setSource(undefined)} />}
    </>
  );
}
