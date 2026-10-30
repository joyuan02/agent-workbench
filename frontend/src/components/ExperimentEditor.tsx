import { useState, type FormEvent } from "react";
import { FlaskConical, Play } from "lucide-react";
import { post } from "../api";
import type { Experiment, Scenario } from "../types";
import { ErrorNote, Field, Modal } from "./ui";

export function ExperimentEditor({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (id: string) => void;
}) {
  const [title, setTitle] = useState("固定报价 vs 逐步让步");
  const [scenario, setScenario] = useState<Scenario>({
    buyer_min: 80,
    buyer_max: 140,
    seller_min: 65,
    seller_max: 125,
    max_rounds: 8,
    seed: 42,
  });
  const [cases, setCases] = useState(30);
  const [initial, setInitial] = useState(0.55);
  const [increment, setIncrement] = useState(0.07);
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(undefined);
    try {
      const result = await post<Experiment>("/experiments", {
        title,
        scenario,
        cases,
        policies: [
          {
            key: "baseline",
            name: "固定报价",
            kind: "fixed",
            initial_fraction: initial,
            concession_step: 0,
            accept_counter: true,
          },
          {
            key: "candidate",
            name: "逐步让步",
            kind: "concession",
            initial_fraction: initial,
            concession_step: increment,
            accept_counter: true,
          },
        ],
      });
      onCreated(result.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "创建失败");
    } finally {
      setSaving(false);
    }
  };
  const numberField = (
    key: keyof Scenario,
    label: string,
    min = 1,
    max = 1000000,
  ) => (
    <Field label={label}>
      <input
        required
        type="number"
        min={min}
        max={max}
        value={scenario[key]}
        onChange={(e) =>
          setScenario({ ...scenario, [key]: Number(e.target.value) })
        }
      />
    </Field>
  );
  return (
    <Modal title="创建策略实验" onClose={onClose} wide>
      <form onSubmit={submit}>
        <div className="notice">
          两种策略使用相同的成对初始场景。以下数值为人工设定的合成资源点。
        </div>
        <Field label="实验名称">
          <input
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        <div className="form-grid">
          {numberField("buyer_min", "买方预算下限")}
          {numberField("buyer_max", "买方预算上限")}
          {numberField("seller_min", "卖方底价下限")}
          {numberField("seller_max", "卖方底价上限")}
        </div>
        <div className="form-grid">
          {numberField("max_rounds", "最大回合", 1, 30)}
          {numberField("seed", "环境随机种子", 0, 2147483647)}
          <Field label="场景数量">
            <input
              type="number"
              min={1}
              max={100}
              value={cases}
              onChange={(e) => setCases(Number(e.target.value))}
            />
          </Field>
          <Field label="初始报价 / 自身预算">
            <input
              type="number"
              min={0.05}
              max={1}
              step={0.01}
              value={initial}
              onChange={(e) => setInitial(Number(e.target.value))}
            />
          </Field>
          <Field label="每轮让步 / 自身预算">
            <input
              type="number"
              min={0}
              max={0.5}
              step={0.01}
              value={increment}
              onChange={(e) => setIncrement(Number(e.target.value))}
            />
          </Field>
        </div>
        <div className="experiment-estimate">
          <FlaskConical size={18} />
          <span>
            {cases * 2} 局 · 最多 {cases * 2 * scenario.max_rounds} 个环境回合 ·
            不调用真实模型
          </span>
        </div>
        <ErrorNote message={error} />
        <div className="modal-actions">
          <button type="button" className="button secondary" onClick={onClose}>
            取消
          </button>
          <button className="button primary" disabled={saving}>
            <Play size={16} />
            {saving ? "创建中…" : "开始对照实验"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
