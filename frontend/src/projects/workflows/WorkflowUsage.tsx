import { useState } from "react";
import { ErrorNote } from "../../components/ui";
import { useQuery } from "../../hooks";
import type { Run } from "./types";

type Measured = {
  status: "observed" | "partial" | "missing";
  value: number | null;
  observed_sum: number | null;
  observed_attempts: number;
  missing_attempts: number;
};

type Counters = {
  attempts: number;
  failed_attempts: number;
  not_sent_attempts: number;
  tool_rounds: number;
  tokens: Record<string, Measured>;
  active_seconds: Measured;
};

type Usage = {
  totals: Counters & {
    reused_steps: number;
    elapsed_seconds: Measured;
    human_wait_seconds: Measured;
    upstream_wait_seconds?: Measured;
  };
  nodes: (Counters & { node_key: string; reused: boolean })[];
  handoffs: {
    unique_edges: number;
    observed_edges: number;
    repeated_source_uses: number;
    edges: {
      target_node_key: string;
      upstream_node_key: string | null;
      kind: string;
      source_id: string | null;
      version_id: string | number | null;
      version_number?: number | null;
      representation_id: string | null;
      input_keys: string[];
      status: "observed" | "bound";
    }[];
  };
};

const sourceNames: Record<string, string> = {
  artifact: "成果",
  material: "材料",
  attachment: "附件",
  human_input: "人工输入",
};

const number = (value: number) => value.toLocaleString("zh-CN");
const duration = (seconds: number) =>
  seconds < 60
    ? `${Math.round(seconds)} 秒`
    : `${(seconds / 60).toFixed(1)} 分钟`;

function measured(value: Measured | undefined, format = number) {
  if (value?.status === "observed" && value.value !== null)
    return format(value.value);
  if (value?.status === "partial" && value.observed_sum !== null)
    return `已知 ${format(value.observed_sum)} · 部分缺失`;
  return "未知";
}

export function WorkflowUsage({
  run,
  onArtifact,
}: {
  run: Run;
  onArtifact: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const query = useQuery<Usage>(
    expanded ? `/project-workflow-runs/${run.id}/usage` : null,
    run.finished_at == null ? 4000 : 0,
  );
  const usage = query.data;
  const titles = Object.fromEntries(
    run.nodes.map((node) => [node.key, node.title]),
  );

  return (
    <details
      className="workflow-card workflow-usage"
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary>用量与交接</summary>
      {expanded && (
        <div className="workflow-stack">
          <ErrorNote message={query.error} />
          {query.error && (
            <button className="button" onClick={query.refresh}>
              重新读取用量
            </button>
          )}
          {query.loading && !usage && (
            <small role="status" className="muted">
              正在读取本轮记录…
            </small>
          )}
          {usage && (
            <>
              <dl className="workflow-usage-metrics">
                <div>
                  <dt>模型执行尝试</dt>
                  <dd>{number(usage.totals.attempts)} 次</dd>
                </div>
                <div>
                  <dt>输入 Token</dt>
                  <dd>
                    {measured(usage.totals.tokens.input_tokens)}
                    {usage.totals.tokens.cached_tokens?.observed_sum !=
                      null && (
                      <small className="muted">
                        {" "}
                        · 缓存读取 {measured(usage.totals.tokens.cached_tokens)}
                      </small>
                    )}
                  </dd>
                </div>
                <div>
                  <dt>输出 Token</dt>
                  <dd>{measured(usage.totals.tokens.output_tokens)}</dd>
                </div>
                <div>
                  <dt>整轮历时</dt>
                  <dd>{measured(usage.totals.elapsed_seconds, duration)}</dd>
                </div>
                <div>
                  <dt>执行累计</dt>
                  <dd>{measured(usage.totals.active_seconds, duration)}</dd>
                </div>
                <div>
                  <dt>等待人工</dt>
                  <dd>{measured(usage.totals.human_wait_seconds, duration)}</dd>
                </div>
                <div>
                  <dt>等待上游</dt>
                  <dd>
                    {measured(usage.totals.upstream_wait_seconds, duration)}
                  </dd>
                </div>
              </dl>
              <small className="muted">
                失败调用 {number(usage.totals.failed_attempts)} 次 · 未发送{" "}
                {number(usage.totals.not_sent_attempts)} 次
                {usage.totals.reused_steps > 0 &&
                  ` · ${number(usage.totals.reused_steps)} 步沿用既有成果`}
                。并行步骤的累计执行时间可能重叠。
              </small>
              <details className="workflow-usage-nodes">
                <summary>各步骤用量</summary>
                <div className="workflow-stack">
                  {usage.nodes.map((node) => (
                    <div key={node.node_key}>
                      <strong>{titles[node.node_key] ?? node.node_key}</strong>
                      {node.reused ? (
                        <small className="muted">
                          沿用既有成果 · 本轮 0 次调用
                        </small>
                      ) : (
                        <small className="muted">
                          {number(node.attempts)} 次尝试 · 输入{" "}
                          {measured(node.tokens.input_tokens)} · 输出{" "}
                          {measured(node.tokens.output_tokens)}
                        </small>
                      )}
                    </div>
                  ))}
                </div>
              </details>
              <div className="workflow-stack">
                <strong>来源交接</strong>
                <small className="muted">
                  {number(usage.handoffs.unique_edges)} 项绑定，
                  {number(usage.handoffs.observed_edges)} 项有发送记录，
                  {number(usage.handoffs.repeated_source_uses)}{" "}
                  次重复使用同一来源。
                </small>
                {usage.handoffs.edges.map((edge) => (
                  <div
                    className="workflow-usage-edge"
                    key={JSON.stringify([
                      edge.target_node_key,
                      edge.upstream_node_key,
                      edge.kind,
                      edge.source_id,
                      edge.version_id,
                      edge.representation_id,
                      edge.input_keys,
                    ])}
                  >
                    <span>
                      {edge.upstream_node_key
                        ? (titles[edge.upstream_node_key] ??
                          edge.upstream_node_key)
                        : (sourceNames[edge.kind] ?? "输入")}{" "}
                      → {titles[edge.target_node_key] ?? edge.target_node_key}
                    </span>
                    <small
                      className="muted"
                      title={
                        typeof edge.version_id === "string"
                          ? edge.version_id
                          : undefined
                      }
                    >
                      {edge.input_keys.join("、")} ·{" "}
                      {edge.version_number != null &&
                        `v${edge.version_number} · `}
                      {edge.status === "observed" ? "有发送记录" : "已绑定"}
                    </small>
                    {edge.kind === "artifact" && edge.source_id && (
                      <button
                        className="button small"
                        onClick={() => onArtifact(edge.source_id!)}
                      >
                        查看来源
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}
    </details>
  );
}
