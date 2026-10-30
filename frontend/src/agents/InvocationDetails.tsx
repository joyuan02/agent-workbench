import { useState } from "react";
import { downloadArtifact } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Loading, Markdown } from "../components/ui";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { StepDiagnostics } from "../conversations/StepDiagnostics";
import type { InvocationDetail } from "./historyTypes";

function Output({ id }: { id: string }) {
  const output = useQuery<{ title: string; content: string }>(
    "/artifacts/" + id,
  );
  const [error, setError] = useState<string>();
  return (
    <div className="history-output">
      <ErrorNote message={output.error || error} />
      {output.data ? (
        <>
          <Markdown content={output.data.content} />
          <button
            className="button secondary"
            onClick={() =>
              void downloadArtifact(id).catch((cause) =>
                setError(String(cause)),
              )
            }
          >
            下载 Markdown
          </button>
        </>
      ) : (
        <Loading />
      )}
    </div>
  );
}
function InvocationContent({
  agentId,
  stepId,
}: {
  agentId: string;
  stepId: string;
}) {
  const detail = useQuery<InvocationDetail>(
    "/agents/" + agentId + "/history/" + stepId,
    5000,
  );
  const [output, setOutput] = useState(false);
  const item = detail.data;
  return (
    <div className="invocation-details">
      <ErrorNote message={detail.error} />
      {!item ? (
        <Loading />
      ) : (
        <>
          <p className="muted">
            {item.agent_name} · v{item.agent_version} · 实际调用{" "}
            {item.call_count} 次
          </p>
          {item.attempts.map((attempt) => (
            <p className="history-attempt-meta" key={attempt.number}>
              第 {attempt.number} 次 ·{" "}
              {new Date(attempt.started_at * 1000).toLocaleString("zh-CN")} ·
              角色 v{attempt.agent_version ?? item.agent_version}
              {attempt.model.model ? " · " + attempt.model.model : ""} ·{" "}
              {attempt.skill_ids.length} 个 Skill · {attempt.input_ids.length}{" "}
              项输入
            </p>
          ))}
          <StepDiagnostics
            step={{
              key: item.step_key,
              name: item.agent_name,
              member_id: "",
              ordinal: 0,
              input_step_keys: [],
              instruction: "",
              attempts: item.attempts,
            }}
          />
          {item.artifact_id && (
            <>
              <button
                className="history-output-toggle"
                aria-expanded={output}
                onClick={() => setOutput((value) => !value)}
              >
                {output ? "收起成果" : "查看成果"}
              </button>
              {output && <Output id={item.artifact_id} />}
            </>
          )}
        </>
      )}
    </div>
  );
}

export function InvocationDetails({
  agentId,
  stepId,
  runId,
}: {
  agentId: string;
  stepId: string;
  runId?: string;
}) {
  return (
    <ErrorBoundary
      scope="invocation"
      resetKey={agentId + ":" + stepId}
      ids={{ runId, stepId }}
    >
      <InvocationContent agentId={agentId} stepId={stepId} />
    </ErrorBoundary>
  );
}
