import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field, Loading } from "../components/ui";

type Sample = {
  input: string;
  required: string;
  baseline: string;
  candidate: string;
};
type Evaluation = {
  id: string;
  title: string;
  config_hash: string;
  scope: string;
  results: {
    key: string;
    label: string;
    passed: number;
    total: number;
    all_passed: boolean;
    cases: { key: string; passed: boolean }[];
  }[];
};
const emptySample = (): Sample => ({
  input: "",
  required: "",
  baseline: "",
  candidate: "",
});

export function EvaluationsPage() {
  const history = useQuery<Evaluation[]>("/evaluations");
  const [title, setTitle] = useState("");
  const [samples, setSamples] = useState<Sample[]>([emptySample()]);
  const [result, setResult] = useState<Evaluation>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const update = (index: number, value: Partial<Sample>) =>
    setSamples(samples.map((s, i) => (i === index ? { ...s, ...value } : s)));
  async function compare() {
    setBusy(true);
    setError(undefined);
    try {
      const compared = await post<Evaluation>("/evaluations", {
        title,
        cases: samples.map((s, index) => ({
          key: "case-" + index,
          input: s.input,
          split: "test",
          required_text: s.required
            .split("\n")
            .map((v) => v.trim())
            .filter(Boolean),
        })),
        candidates: [
          {
            key: "baseline",
            label: "原配置",
            outputs: Object.fromEntries(
              samples.map((s, i) => ["case-" + i, s.baseline]),
            ),
          },
          {
            key: "candidate",
            label: "候选配置",
            outputs: Object.fromEntries(
              samples.map((s, i) => ["case-" + i, s.candidate]),
            ),
          },
        ],
      });
      setResult(compared);
      history.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "比较失败");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="evaluation-page" aria-label="离线评估">
      <p className="muted">
        使用相同案例检查两份输出。这里只检查明确规则，不调用模型。
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void compare();
        }}
      >
        <fieldset disabled={busy}>
          <Field label="评估名称">
            <input
              required
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </Field>
          {samples.map((sample, index) => (
            <fieldset className="task-step-editor" key={index}>
              <legend>案例 {index + 1}</legend>
              <Field label="相同输入（可选）">
                <textarea
                  maxLength={20000}
                  rows={2}
                  value={sample.input}
                  onChange={(e) => update(index, { input: e.target.value })}
                />
              </Field>
              <Field
                label="必须保留的文本"
                help="每行一项，按原文匹配；通过不代表语义或事实正确。"
              >
                <textarea
                  required
                  maxLength={10000}
                  rows={2}
                  value={sample.required}
                  onChange={(e) => update(index, { required: e.target.value })}
                />
              </Field>
              <div className="form-grid">
                <Field label="原配置输出">
                  <textarea
                    required
                    maxLength={100000}
                    rows={5}
                    value={sample.baseline}
                    onChange={(e) =>
                      update(index, { baseline: e.target.value })
                    }
                  />
                </Field>
                <Field label="候选配置输出">
                  <textarea
                    required
                    maxLength={100000}
                    rows={5}
                    value={sample.candidate}
                    onChange={(e) =>
                      update(index, { candidate: e.target.value })
                    }
                  />
                </Field>
              </div>
              {samples.length > 1 && (
                <button
                  type="button"
                  className="button secondary"
                  onClick={() =>
                    setSamples(samples.filter((_, i) => i !== index))
                  }
                >
                  移除案例
                </button>
              )}
            </fieldset>
          ))}
          <div className="modal-actions">
            <button
              type="button"
              className="button secondary"
              disabled={samples.length >= 30}
              onClick={() => setSamples([...samples, emptySample()])}
            >
              添加案例
            </button>
            <button className="button primary">
              {busy ? "比较中" : "比较并保存"}
            </button>
          </div>
        </fieldset>
      </form>
      <ErrorNote message={error || history.error} />
      {result && <EvaluationResult value={result} />}
      <details>
        <summary>评估记录</summary>
        {history.loading ? (
          <Loading />
        ) : (
          history.data?.map((row) => (
            <button
              className="button secondary"
              key={row.id}
              onClick={() => setResult(row)}
            >
              {row.title}
            </button>
          ))
        )}
      </details>
    </section>
  );
}

function EvaluationResult({ value }: { value: Evaluation }) {
  return (
    <div className="text-section">
      <h3>{value.title}</h3>
      <table>
        <thead>
          <tr>
            <th>配置</th>
            <th>通过案例</th>
            <th>全部通过</th>
          </tr>
        </thead>
        <tbody>
          {value.results.map((r) => (
            <tr key={r.key}>
              <td>{r.label}</td>
              <td>
                {r.passed} / {r.total}
              </td>
              <td>{r.all_passed ? "是" : "否"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <small className="muted">{value.scope}</small>
    </div>
  );
}
