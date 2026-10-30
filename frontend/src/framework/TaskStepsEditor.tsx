import type { Agent } from "../types";
import { Field } from "../components/ui";
import type { Capability, TaskStep } from "./types";
import { useQuery } from "../hooks";

export function TaskStepsEditor({
  value,
  agents,
  onChange,
}: {
  value: TaskStep[];
  agents: Agent[];
  onChange: (v: TaskStep[]) => void;
}) {
  const capabilities = useQuery<Capability[]>("/capabilities");
  const update = (key: string, change: Partial<TaskStep>) =>
    onChange(value.map((s) => (s.key === key ? { ...s, ...change } : s)));
  return (
    <details className="advanced">
      <summary>
        自定义步骤{value.length ? ` · ${value.length}` : "（可选）"}
      </summary>
      {value.length === 0 && (
        <p className="muted">留空时使用任务描述中的安排或负责人。</p>
      )}
      {value.map((step, index) => (
        <fieldset className="task-step-editor" key={step.key}>
          <legend>步骤 {index + 1}</legend>
          <Field label="执行智能体">
            <select
              required
              value={step.agent_id}
              onChange={(e) => update(step.key, { agent_id: e.target.value })}
            >
              <option value="">请选择</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </Field>
          <details className="advanced">
            <summary>必需能力</summary>
            <p className="muted">
              还需为执行智能体选择并授权；缺少时会停止此步骤。
            </p>
            {capabilities.data
              ?.filter((c) => c.enabled && c.available)
              .map((c) => (
                <label className="check-row" key={c.id}>
                  <input
                    type="checkbox"
                    checked={
                      step.required_capability_ids?.includes(c.id) ?? false
                    }
                    onChange={(e) =>
                      update(step.key, {
                        required_capability_ids: e.target.checked
                          ? [...(step.required_capability_ids ?? []), c.id]
                          : (step.required_capability_ids ?? []).filter(
                              (id) => id !== c.id,
                            ),
                      })
                    }
                  />
                  {c.name}
                </label>
              ))}
          </details>
          <Field label="本步要求">
            <textarea
              required
              maxLength={10000}
              rows={2}
              value={step.instruction}
              onChange={(e) =>
                update(step.key, { instruction: e.target.value })
              }
            />
          </Field>
          <Field label="本步输入范围">
            <select
              value={step.context_policy?.mode ?? ""}
              onChange={(e) =>
                update(step.key, {
                  context_policy: e.target.value
                    ? {
                        mode: e.target.value as
                          "strict" | "dependencies" | "shared",
                      }
                    : null,
                })
              }
            >
              <option value="">沿用任务设置</option>
              <option value="strict">严格独立</option>
              <option value="dependencies">指定输入与共享资料</option>
              <option value="shared">共享讨论</option>
            </select>
          </Field>
          {value
            .filter((s) => s.key !== step.key)
            .map((other) => (
              <div className="step-dependency" key={other.key}>
                <label>
                  <input
                    type="checkbox"
                    checked={step.depends_on.includes(other.key)}
                    onChange={(e) =>
                      update(step.key, {
                        depends_on: e.target.checked
                          ? [...step.depends_on, other.key]
                          : step.depends_on.filter((k) => k !== other.key),
                        input_step_keys: e.target.checked
                          ? [...step.input_step_keys, other.key]
                          : step.input_step_keys.filter((k) => k !== other.key),
                      })
                    }
                  />
                  等待步骤 {value.indexOf(other) + 1}
                </label>
                <label>
                  <input
                    type="checkbox"
                    disabled={!step.depends_on.includes(other.key)}
                    checked={step.input_step_keys.includes(other.key)}
                    onChange={(e) =>
                      update(step.key, {
                        input_step_keys: e.target.checked
                          ? [...step.input_step_keys, other.key]
                          : step.input_step_keys.filter((k) => k !== other.key),
                      })
                    }
                  />
                  读取成果
                </label>
              </div>
            ))}
          <button
            type="button"
            className="button secondary"
            onClick={() =>
              onChange(
                value
                  .filter((s) => s.key !== step.key)
                  .map((s) => ({
                    ...s,
                    depends_on: s.depends_on.filter((k) => k !== step.key),
                    input_step_keys: s.input_step_keys.filter(
                      (k) => k !== step.key,
                    ),
                  })),
              )
            }
          >
            移除步骤
          </button>
        </fieldset>
      ))}
      <button
        type="button"
        className="button secondary"
        disabled={value.length >= 12}
        onClick={() =>
          onChange([
            ...value,
            {
              key: "step-" + crypto.randomUUID().slice(0, 8),
              agent_id: "",
              instruction: "",
              depends_on: [],
              input_step_keys: [],
            },
          ])
        }
      >
        添加步骤
      </button>
    </details>
  );
}
