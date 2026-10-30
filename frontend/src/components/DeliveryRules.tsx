import type { AgentConfig } from "../types";
import { Field } from "./ui";
export function DeliveryRules({
  rules,
  onChange,
}: {
  rules: NonNullable<AgentConfig["delivery_checks"]>;
  onChange: (value: NonNullable<AgentConfig["delivery_checks"]>) => void;
}) {
  return (
    <details className="channel-advanced">
      <summary>结构与数值检查（可选）</summary>
      <p className="muted">
        仅在你要求 JSON 时使用。检查通过表示满足这些明确规则，事实仍需审查。
      </p>
      {rules.map((r, i) => (
        <div key={i} className="memory-entry">
          <Field label="检查类型">
            <select
              value={r.kind}
              onChange={(e) =>
                onChange(
                  rules.map((v, j) =>
                    j === i ? { kind: e.target.value as typeof r.kind } : v,
                  ),
                )
              }
            >
              <option value="json_object">JSON 对象</option>
              <option value="required_keys">JSON 必需字段</option>
              <option value="number_equals">JSON 数值相等</option>
            </select>
          </Field>
          {r.kind === "required_keys" && (
            <Field label="必需字段（逗号分隔）">
              <input
                value={r.keys?.join(",") ?? ""}
                onChange={(e) =>
                  onChange(
                    rules.map((v, j) =>
                      j === i
                        ? {
                            ...v,
                            keys: e.target.value
                              .split(",")
                              .map((s) => s.trim())
                              .filter(Boolean),
                          }
                        : v,
                    ),
                  )
                }
              />
            </Field>
          )}
          {r.kind === "number_equals" && (
            <>
              <Field label="字段路径（点分隔）">
                <input
                  value={r.path?.join(".") ?? ""}
                  onChange={(e) =>
                    onChange(
                      rules.map((v, j) =>
                        j === i
                          ? {
                              ...v,
                              path: e.target.value.split(".").filter(Boolean),
                            }
                          : v,
                      ),
                    )
                  }
                />
              </Field>
              <Field label="期望值">
                <input
                  required
                  type="number"
                  step="any"
                  value={r.expected ?? ""}
                  onChange={(e) =>
                    onChange(
                      rules.map((v, j) =>
                        j === i
                          ? {
                              ...v,
                              expected: e.target.value
                                ? Number(e.target.value)
                                : null,
                            }
                          : v,
                      ),
                    )
                  }
                />
              </Field>
            </>
          )}
          <button
            type="button"
            className="button ghost"
            onClick={() => onChange(rules.filter((_, j) => i !== j))}
          >
            移除检查
          </button>
        </div>
      ))}
      <button
        type="button"
        className="button secondary"
        disabled={rules.length >= 20}
        onClick={() => onChange([...rules, { kind: "json_object" }])}
      >
        添加检查
      </button>
    </details>
  );
}
