import { Field } from "../components/ui";
import type { RuleEnvironment, Strategy } from "./types";
import { identifier } from "./types";

export function RuleEditor({
  value,
  onChange,
  strategies,
  onStrategiesChange,
}: {
  value: RuleEnvironment;
  onChange: (next: RuleEnvironment) => void;
  strategies: Strategy[];
  onStrategiesChange: (next: Strategy[]) => void;
}) {
  const keys = Object.keys(value.initial);
  const rename = (old: string, name: string) => {
    if (!name || name === old || keys.includes(name)) return;
    const mapping = (record: Record<string, number> | undefined) =>
      Object.fromEntries(
        Object.entries(record ?? {}).map(([k, v]) => [k === old ? name : k, v]),
      );
    onChange({
      ...value,
      initial: mapping(value.initial),
      lower_bounds: mapping(value.lower_bounds),
      upper_bounds: mapping(value.upper_bounds),
      goals_at_least: mapping(value.goals_at_least),
      actions: value.actions.map((a) => ({
        ...a,
        changes: mapping(a.changes),
        requires_at_least: mapping(a.requires_at_least),
      })),
    });
  };
  const number = (
    record: Record<string, number> | undefined,
    key: string,
    text: string,
  ) => {
    const result = { ...record };
    if (text === "") delete result[key];
    else result[key] = Number(text);
    return result;
  };
  return (
    <div className="rule-form-editor">
      <Field label="场景名称">
        <input
          value={value.name ?? "规则场景"}
          maxLength={100}
          onChange={(e) => onChange({ ...value, name: e.target.value })}
        />
      </Field>
      <Field
        label="状态与目标"
        help="状态是本实验的整数数值。目标表示结束时至少达到多少；质量等分数由本场景定义。边界留空表示不设置该边界。"
      >
        <div className="rule-state-table">
          <table>
            <thead>
              <tr>
                <th>状态名称</th>
                <th>初始值</th>
                <th>最低值</th>
                <th>最高值</th>
                <th>目标至少</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {keys.map((key) => (
                <tr key={key}>
                  <td>
                    <input
                      aria-label={key + "名称"}
                      defaultValue={key}
                      key={key}
                      onBlur={(e) => rename(key, e.target.value.trim())}
                      maxLength={80}
                    />
                  </td>
                  {(
                    [
                      "initial",
                      "lower_bounds",
                      "upper_bounds",
                      "goals_at_least",
                    ] as const
                  ).map((field) => (
                    <td key={field}>
                      <input
                        type="number"
                        step={1}
                        aria-label={
                          key +
                          {
                            initial: "初始值",
                            lower_bounds: "最低值",
                            upper_bounds: "最高值",
                            goals_at_least: "目标至少",
                          }[field]
                        }
                        min={-1000000000}
                        max={1000000000}
                        value={value[field]?.[key] ?? ""}
                        onChange={(e) =>
                          onChange({
                            ...value,
                            [field]: number(value[field], key, e.target.value),
                          })
                        }
                      />
                    </td>
                  ))}
                  <td>
                    <button
                      type="button"
                      className="text-button"
                      disabled={keys.length === 1}
                      onClick={() => {
                        const strip = (
                          record: Record<string, number> | undefined,
                        ) =>
                          Object.fromEntries(
                            Object.entries(record ?? {}).filter(
                              ([k]) => k !== key,
                            ),
                          );
                        onChange({
                          ...value,
                          initial: strip(value.initial),
                          lower_bounds: strip(value.lower_bounds),
                          upper_bounds: strip(value.upper_bounds),
                          goals_at_least: strip(value.goals_at_least),
                          actions: value.actions.map((a) => ({
                            ...a,
                            changes: strip(a.changes),
                            requires_at_least: strip(a.requires_at_least),
                          })),
                        });
                      }}
                    >
                      移除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Field>
      <button
        type="button"
        className="button secondary small"
        disabled={keys.length >= 30}
        onClick={() => {
          let name = "状态" + (keys.length + 1);
          while (keys.includes(name)) name += "_";
          onChange({ ...value, initial: { ...value.initial, [name]: 0 } });
        }}
      >
        添加状态
      </button>
      <Field
        label="场景动作"
        help="定义每次动作对状态的加减，以及动作执行前必须满足的条件。违反前置条件或边界时，程序拒绝动作并保留原状态。"
      >
        <div className="rule-actions">
          {value.actions.map((action, index) => (
            <details key={index} open={value.actions.length <= 3}>
              <summary>{action.name || "未命名动作"}</summary>
              <div className="rule-action-fields">
                <Field label="动作名称">
                  <input
                    value={action.name}
                    maxLength={80}
                    onChange={(e) => {
                      const actions = value.actions.map((a, i) =>
                        i === index ? { ...a, name: e.target.value } : a,
                      );
                      onChange({ ...value, actions });
                      onStrategiesChange(
                        strategies.map((s) => ({
                          ...s,
                          actions: s.actions.map((name) =>
                            name === action.name ? e.target.value : name,
                          ),
                        })),
                      );
                    }}
                  />
                </Field>
                <table>
                  <thead>
                    <tr>
                      <th>状态</th>
                      <th>变化量</th>
                      <th>动作前至少</th>
                    </tr>
                  </thead>
                  <tbody>
                    {keys.map((key) => (
                      <tr key={key}>
                        <td>{key}</td>
                        <td>
                          <input
                            type="number"
                            aria-label={`${action.name} ${key}变化量`}
                            step={1}
                            value={action.changes[key] ?? 0}
                            onChange={(e) =>
                              onChange({
                                ...value,
                                actions: value.actions.map((a, i) =>
                                  i === index
                                    ? {
                                        ...a,
                                        changes: {
                                          ...a.changes,
                                          [key]: Number(e.target.value),
                                        },
                                      }
                                    : a,
                                ),
                              })
                            }
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            aria-label={`${action.name} ${key}前置条件`}
                            step={1}
                            value={action.requires_at_least?.[key] ?? ""}
                            onChange={(e) =>
                              onChange({
                                ...value,
                                actions: value.actions.map((a, i) =>
                                  i === index
                                    ? {
                                        ...a,
                                        requires_at_least: number(
                                          a.requires_at_least,
                                          key,
                                          e.target.value,
                                        ),
                                      }
                                    : a,
                                ),
                              })
                            }
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <button
                  type="button"
                  className="text-button danger"
                  disabled={value.actions.length === 1}
                  onClick={() => {
                    onChange({
                      ...value,
                      actions: value.actions.filter((_, i) => i !== index),
                    });
                    onStrategiesChange(
                      strategies.map((s) => ({
                        ...s,
                        actions: s.actions.filter(
                          (name) => name !== action.name,
                        ),
                      })),
                    );
                  }}
                >
                  移除此动作及方案中的对应步骤
                </button>
              </div>
            </details>
          ))}
        </div>
      </Field>
      <button
        type="button"
        className="button secondary small"
        disabled={value.actions.length >= 30}
        onClick={() => {
          let name = "动作" + (value.actions.length + 1);
          while (value.actions.some((a) => a.name === name)) name += "_";
          onChange({
            ...value,
            actions: [
              ...value.actions,
              { name, changes: { [keys[0]]: 0 }, requires_at_least: {} },
            ],
          });
        }}
      >
        添加动作
      </button>
      <Field
        label="每个案例的动作步数保护"
        help="用于结束过长的动作序列或防止循环。规则策略对比与智能体方案使用相同规则。"
      >
        <input
          type="number"
          min={1}
          max={100}
          value={value.max_steps}
          onChange={(e) =>
            onChange({ ...value, max_steps: Number(e.target.value) })
          }
        />
      </Field>
    </div>
  );
}

export function StrategyEditor({
  strategies,
  actions,
  onChange,
}: {
  strategies: Strategy[];
  actions: string[];
  onChange: (value: Strategy[]) => void;
}) {
  return (
    <Field
      label="参与比较的规则方案"
      help="每个方案是一组有顺序的动作。系统按同一组初始案例执行并检查，方案名称可以直接用中文。"
    >
      <div className="strategy-editor">
        {strategies.map((s, index) => (
          <section className="strategy-form-card" key={s.key}>
            <div className="strategy-form-heading">
              <input
                aria-label={`方案${index + 1}名称`}
                value={s.name ?? s.key}
                maxLength={100}
                onChange={(e) =>
                  onChange(
                    strategies.map((p, i) =>
                      i === index ? { ...p, name: e.target.value } : p,
                    ),
                  )
                }
              />
              <button
                type="button"
                className="text-button"
                disabled={strategies.length <= 2}
                onClick={() =>
                  onChange(strategies.filter((_, i) => i !== index))
                }
              >
                移除方案
              </button>
            </div>
            <ol>
              {s.actions.map((name, step) => (
                <li key={step}>
                  <span>{name}</span>
                  <div>
                    <button
                      type="button"
                      aria-label={`上移 ${name} 第${step + 1}步`}
                      disabled={!step}
                      onClick={() => {
                        const sequence = [...s.actions];
                        [sequence[step - 1], sequence[step]] = [
                          sequence[step],
                          sequence[step - 1],
                        ];
                        onChange(
                          strategies.map((p, i) =>
                            i === index ? { ...p, actions: sequence } : p,
                          ),
                        );
                      }}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      aria-label={`移除 ${name} 第${step + 1}步`}
                      onClick={() =>
                        onChange(
                          strategies.map((p, i) =>
                            i === index
                              ? {
                                  ...p,
                                  actions: p.actions.filter(
                                    (_, j) => j !== step,
                                  ),
                                }
                              : p,
                          ),
                        )
                      }
                    >
                      ×
                    </button>
                  </div>
                </li>
              ))}
            </ol>
            <select
              aria-label={`给方案${index + 1}添加动作`}
              value=""
              onChange={(e) => {
                if (e.target.value)
                  onChange(
                    strategies.map((p, i) =>
                      i === index
                        ? { ...p, actions: [...p.actions, e.target.value] }
                        : p,
                    ),
                  );
              }}
            >
              <option value="">＋ 添加一个动作</option>
              {actions.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
          </section>
        ))}
        <button
          className="button secondary"
          type="button"
          disabled={strategies.length >= 8}
          onClick={() =>
            onChange([
              ...strategies,
              {
                key: identifier(),
                name: `方案${strategies.length + 1}`,
                actions: [],
              },
            ])
          }
        >
          添加比较方案
        </button>
      </div>
    </Field>
  );
}
