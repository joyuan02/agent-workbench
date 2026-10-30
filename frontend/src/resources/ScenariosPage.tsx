import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Field, Modal } from "../components/ui";
import type { Scenario } from "./types";

type Comparison = {
  id: string;
  title: string;
  config_hash: string;
  results: { key: string; goal_met: number; legal: number; total: number }[];
};
function JsonEditor({
  kind,
  onClose,
  onSaved,
}: {
  kind: "scene" | "comparison";
  onClose: () => void;
  onSaved: () => void;
}) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const help =
    kind === "scene"
      ? '{"title":"…","environment":{"initial":{"budget":10,"score":0},"lower_bounds":{"budget":0},"goals_at_least":{"score":1},"actions":[{"name":"try","changes":{"budget":-1,"score":1}}]},"positions":{"planner":{"observed_keys":["budget","score"],"action_names":["try"]}}}'
      : '{"title":"…","cases":[{环境定义}],"strategies":[{"key":"A","actions":["try"]},{"key":"B","actions":[]}],"repetitions":1}';
  return (
    <Modal
      title={kind === "scene" ? "新建规则场景" : "比较策略"}
      onClose={onClose}
      wide
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setBusy(true);
          setError(undefined);
          void (async () => {
            try {
              await post(
                kind === "scene" ? "/scenarios" : "/scenario-comparisons",
                JSON.parse(text),
              );
              onSaved();
              onClose();
            } catch (cause) {
              setError(cause instanceof Error ? cause.message : "保存失败");
            } finally {
              setBusy(false);
            }
          })();
        }}
      >
        <Field
          label="定义（JSON）"
          help={
            kind === "scene"
              ? "整数状态、动作变化、前置条件、边界、目标及位置可见范围。隐藏状态由服务保存。"
              : "相同案例比较有限动作序列；不调用模型。确定性重复不会增加独立样本。"
          }
        >
          <textarea
            className="code-input"
            rows={16}
            value={text}
            onChange={(e) => setText(e.target.value)}
            required
            maxLength={100000}
          />
        </Field>
        <details>
          <summary>结构参考</summary>
          <pre className="code-input">{help}</pre>
        </details>
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button className="button primary" disabled={busy}>
            {busy ? "保存中…" : "保存"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
export function ScenariosPage() {
  const scenes = useQuery<Scenario[]>("/scenarios", 3000);
  const comparisons = useQuery<Comparison[]>("/scenario-comparisons");
  const [editor, setEditor] = useState<"scene" | "comparison">();
  const [selected, setSelected] = useState<string>();
  const detail = useQuery<Scenario>(
    selected ? "/scenarios/" + selected : null,
    selected ? 3000 : 0,
  );
  return (
    <div>
      <div className="toolbar">
        <button className="button secondary" onClick={() => setEditor("scene")}>
          新建规则场景
        </button>
        <button
          className="button secondary"
          onClick={() => setEditor("comparison")}
        >
          比较策略
        </button>
      </div>
      <ErrorNote message={scenes.error || comparisons.error} />
      <p className="muted">结果只适用于定义的规则与假设；不表示现实成功率。</p>
      {scenes.data?.map((s) => (
        <section className="memory-entry" key={s.id}>
          <strong>{s.title}</strong>
          <small>
            v{s.revision} · {s.steps}/{s.max_steps} 步 ·{" "}
            {s.goal_met ? "目标达到" : "目标未达到"}
          </small>
          <button
            className="button secondary"
            onClick={() => setSelected(s.id)}
          >
            状态与轨迹
          </button>
        </section>
      ))}
      {comparisons.data?.map((c) => (
        <section className="memory-entry" key={c.id}>
          <strong>{c.title}</strong>
          <table>
            <thead>
              <tr>
                <th>策略</th>
                <th>规则合法</th>
                <th>目标达到</th>
                <th>样本</th>
              </tr>
            </thead>
            <tbody>
              {c.results.map((r) => (
                <tr key={r.key}>
                  <td>{r.key}</td>
                  <td>{r.legal}</td>
                  <td>{r.goal_met}</td>
                  <td>{r.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <small>{c.config_hash.slice(0, 12)}</small>
        </section>
      ))}
      {editor && (
        <JsonEditor
          kind={editor}
          onClose={() => setEditor(undefined)}
          onSaved={() => {
            scenes.refresh();
            comparisons.refresh();
          }}
        />
      )}
      {selected && (
        <Modal
          title={detail.data?.title ?? "场景"}
          onClose={() => setSelected(undefined)}
          wide
        >
          <ErrorNote message={detail.error} />
          <p className="muted">
            用户视图包含完整状态；智能体只能通过获准位置观察。
          </p>
          <pre className="code-input">
            {JSON.stringify(detail.data, null, 2)}
          </pre>
        </Modal>
      )}
    </div>
  );
}
