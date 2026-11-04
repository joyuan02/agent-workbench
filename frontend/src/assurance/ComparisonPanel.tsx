import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field, Markdown } from "../components/ui";

type Comparison = {
  id: string;
  input_hash: string;
  scope: string;
  candidates: {
    agent_version_id: string;
    version: number;
    status: string;
    body: string;
    error?: string;
    truncated: boolean;
    used_calls: number;
  }[];
};
export function ComparisonPanel({
  conversationId,
  executionId,
  ownerAgentId,
}: {
  conversationId: string;
  executionId?: string;
  ownerAgentId?: string | null;
}) {
  const versions = useQuery<
    { id: string; version: number; mode: string; skill_count: number }[]
  >(ownerAgentId ? `/assurance/agents/${ownerAgentId}/versions` : null);
  const comparisons = useQuery<Comparison[]>(
    `/assurance/conversations/${conversationId}/comparisons`,
    5000,
  );
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const start = async () => {
    if (!executionId) return;
    setBusy(true);
    setError(undefined);
    try {
      await post(
        `/assurance/conversations/${conversationId}/comparisons`,
        { execution_id: executionId, agent_version_ids: selected },
        { "Idempotency-Key": crypto.randomUUID() },
      );
      comparisons.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "比较失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="work-comparisons">
      <p className="muted">
        为单步骤任务真正生成候选答案。使用相同冻结资料、模型和生成配置；保持正式任务不变。结果需对照事实评议，不以“检查通过”自动判胜。
      </p>
      <Field label="选择负责人版本（2至4个）">
        <div>
          {versions.data?.map((v) => (
            <label className="work-choice" key={v.id}>
              <input
                type="checkbox"
                checked={selected.includes(v.id)}
                disabled={!selected.includes(v.id) && selected.length >= 4}
                onChange={(e) =>
                  setSelected(
                    e.target.checked
                      ? [...selected, v.id]
                      : selected.filter((id) => id !== v.id),
                  )
                }
              />
              v{v.version} · {v.mode === "off" ? "原流程" : "工作检查"} ·{" "}
              {v.skill_count} Skills
            </label>
          ))}
        </div>
      </Field>
      {!ownerAgentId && <p className="muted">请先指定任务负责人。</p>}
      <ErrorNote message={error ?? versions.error ?? comparisons.error} />
      <button
        className="button secondary"
        disabled={busy || !executionId || selected.length < 2}
        onClick={() => void start()}
      >
        {busy ? "建立比较中…" : "生成并比较（会调用模型）"}
      </button>
      {comparisons.data?.map((c) => (
        <details className="work-entry" key={c.id} open>
          <summary>冻结资料比较 · {c.input_hash.slice(0, 10)}</summary>
          <p className="muted">{c.scope}</p>
          <div className="work-comparison-grid">
            {c.candidates.map((v) => (
              <section key={v.agent_version_id}>
                <h4>
                  v{v.version} · {v.status}
                </h4>
                <p className="muted">模型请求 {v.used_calls} 次</p>
                <ErrorNote message={v.error} />
                <Markdown content={v.body || "等待生成…"} />
                {v.truncated && <p className="muted">此处展示前四万字符。</p>}
              </section>
            ))}
          </div>
        </details>
      ))}
    </div>
  );
}
