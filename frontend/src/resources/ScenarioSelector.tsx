import { Field } from "../components/ui";
import { useQuery } from "../hooks";
import type { Agent } from "../types";
import type { Scenario, ScenarioPolicy } from "./types";

export function ScenarioSelector({
  value,
  onChange,
}: {
  value?: ScenarioPolicy;
  onChange: (value: ScenarioPolicy) => void;
}) {
  const scenes = useQuery<Scenario[]>("/scenarios");
  const agents = useQuery<Agent[]>("/agents");
  const selected = scenes.data?.find((s) => s.id === value?.session_id);
  return (
    <>
      <Field label="规则场景">
        <select
          value={value?.session_id ?? ""}
          onChange={(e) =>
            onChange({ session_id: e.target.value || null, bindings: {} })
          }
        >
          <option value="">未关联</option>
          {scenes.data?.map((s) => (
            <option key={s.id} value={s.id}>
              {s.title}
            </option>
          ))}
        </select>
      </Field>
      {selected && (
        <details className="advanced">
          <summary>场景参与者</summary>
          <p className="muted">
            按位置分配可见状态与动作。执行智能体还需选择并获准场景能力。
          </p>
          {agents.data?.map((a) => (
            <Field key={a.id} label={a.name}>
              <select
                value={value?.bindings?.[a.id] ?? ""}
                onChange={(e) => {
                  const bindings = { ...value?.bindings };
                  if (e.target.value) bindings[a.id] = e.target.value;
                  else delete bindings[a.id];
                  onChange({ ...value, bindings });
                }}
              >
                <option value="">不参与</option>
                {selected.positions.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </Field>
          ))}
        </details>
      )}
    </>
  );
}
