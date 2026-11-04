import { Field } from "../components/ui";
import { field, uid } from "./NotebookFields";
import type { Notebook, Calculation } from "./types";
export function ParametersEditor({
  data,
  setData,
  calculation,
  inheritedKeys,
  inheritedChecks,
}: {
  data: Notebook;
  setData: (data: Notebook) => void;
  calculation: Calculation;
  inheritedKeys: string[];
  inheritedChecks: string[];
}) {
  return (
    <details>
      <summary>共享参数与核算（{data.parameters.length}）</summary>
      <p className="muted">
        输入值与假设分开；公式引用参数编号，支持四则运算和单位检查。修改参数后重新核算其依赖。
      </p>
      {data.parameters.map((p, i) => (
        <fieldset
          className="work-entry"
          key={p.key}
          disabled={inheritedKeys.includes(p.key)}
        >
          {inheritedKeys.includes(p.key) && (
            <small>共享基准 · 请在来源任务修改</small>
          )}
          <div className="work-pair">
            <Field label="参数编号">
              <input
                value={p.key}
                maxLength={60}
                onChange={(e) =>
                  setData({
                    ...data,
                    parameters: data.parameters.map((q, n) =>
                      n === i ? { ...q, key: e.target.value } : q,
                    ),
                  })
                }
              />
            </Field>
            <Field label="名称">
              <input
                value={p.label}
                maxLength={200}
                onChange={(e) =>
                  setData({
                    ...data,
                    parameters: data.parameters.map((q, n) =>
                      n === i ? { ...q, label: e.target.value } : q,
                    ),
                  })
                }
              />
            </Field>
          </div>
          <div className="work-pair">
            <Field label="输入值">
              <input
                value={p.value}
                maxLength={40}
                onChange={(e) =>
                  setData({
                    ...data,
                    parameters: data.parameters.map((q, n) =>
                      n === i ? { ...q, value: e.target.value } : q,
                    ),
                  })
                }
              />
            </Field>
            <Field label="单位">
              <select
                value={p.unit}
                onChange={(e) =>
                  setData({
                    ...data,
                    parameters: data.parameters.map((q, n) =>
                      n === i ? { ...q, unit: e.target.value } : q,
                    ),
                  })
                }
              >
                {[
                  "数",
                  "套",
                  "人",
                  "组",
                  "元",
                  "元/套",
                  "分钟",
                  "小时",
                  "%",
                ].map((u) => (
                  <option key={u}>{u}</option>
                ))}
              </select>
            </Field>
          </div>
          <Field label="来源类型">
            <select
              value={p.provenance}
              onChange={(e) =>
                setData({
                  ...data,
                  parameters: data.parameters.map((q, n) =>
                    n === i ? { ...q, provenance: e.target.value } : q,
                  ),
                })
              }
            >
              <option value="given">题设给定</option>
              <option value="assumption">假设估计</option>
              <option value="reported_observation">
                记录的观察／实测（仍需核对）
              </option>
            </select>
          </Field>
          {field("来源与口径", p.basis, (v) =>
            setData({
              ...data,
              parameters: data.parameters.map((q, n) =>
                n === i ? { ...q, basis: v } : q,
              ),
            }),
          )}
          <Field label="公式（留空时使用输入值）">
            <input
              value={p.expression}
              maxLength={300}
              placeholder="如 sets * price + tools"
              onChange={(e) =>
                setData({
                  ...data,
                  parameters: data.parameters.map((q, n) =>
                    n === i ? { ...q, expression: e.target.value } : q,
                  ),
                })
              }
            />
          </Field>
          <button
            type="button"
            className="button ghost small"
            onClick={() =>
              setData({
                ...data,
                parameters: data.parameters.filter((_, n) => n !== i),
              })
            }
          >
            移除参数
          </button>
        </fieldset>
      ))}
      <button
        type="button"
        className="button secondary small"
        disabled={data.parameters.length >= 60}
        onClick={() =>
          setData({
            ...data,
            parameters: [
              ...data.parameters,
              {
                key: uid("p_"),
                label: "新参数",
                value: "0",
                unit: "数",
                basis: "",
                scenario: "基准",
                provenance: "assumption",
                source: "",
                expression: "",
              },
            ],
          })
        }
      >
        添加参数
      </button>
      {data.checks.map((check, i) => (
        <fieldset
          className="work-entry"
          key={check.key}
          disabled={inheritedChecks.includes(check.key)}
        >
          <Field label="关系名称">
            <input
              value={check.title}
              onChange={(e) =>
                setData({
                  ...data,
                  checks: data.checks.map((c, n) =>
                    n === i ? { ...c, title: e.target.value } : c,
                  ),
                })
              }
            />
          </Field>
          <div className="work-pair">
            <Field label="左侧公式">
              <input
                value={check.left}
                onChange={(e) =>
                  setData({
                    ...data,
                    checks: data.checks.map((c, n) =>
                      n === i ? { ...c, left: e.target.value } : c,
                    ),
                  })
                }
              />
            </Field>
            <Field label="右侧公式">
              <input
                value={check.right}
                onChange={(e) =>
                  setData({
                    ...data,
                    checks: data.checks.map((c, n) =>
                      n === i ? { ...c, right: e.target.value } : c,
                    ),
                  })
                }
              />
            </Field>
          </div>
          <select
            aria-label="核算关系"
            value={check.operator}
            onChange={(e) =>
              setData({
                ...data,
                checks: data.checks.map((c, n) =>
                  n === i
                    ? { ...c, operator: e.target.value as "eq" | "le" | "ge" }
                    : c,
                ),
              })
            }
          >
            <option value="eq">等于</option>
            <option value="le">不超过</option>
            <option value="ge">不少于</option>
          </select>
          <Field label="结果单位">
            <select
              value={check.unit}
              onChange={(e) =>
                setData({
                  ...data,
                  checks: data.checks.map((c, n) =>
                    n === i ? { ...c, unit: e.target.value } : c,
                  ),
                })
              }
            >
              {["数", "套", "人", "组", "元", "分钟", "小时", "%"].map((u) => (
                <option key={u}>{u}</option>
              ))}
            </select>
          </Field>
          <label className="work-choice">
            <input
              type="checkbox"
              checked={check.hard}
              onChange={(e) =>
                setData({
                  ...data,
                  checks: data.checks.map((c, n) =>
                    n === i ? { ...c, hard: e.target.checked } : c,
                  ),
                })
              }
            />
            作为必需条件
          </label>
          <button
            type="button"
            className="button ghost small"
            onClick={() =>
              setData({
                ...data,
                checks: data.checks.filter((_, n) => n !== i),
              })
            }
          >
            移除关系
          </button>
        </fieldset>
      ))}
      <button
        type="button"
        className="button secondary small"
        onClick={() =>
          setData({
            ...data,
            checks: [
              ...data.checks,
              {
                key: uid("check_"),
                title: "新核算关系",
                left: "0",
                right: "0",
                operator: "le",
                unit: "数",
                hard: false,
              },
            ],
          })
        }
      >
        添加核算关系
      </button>
      {calculation.parameters.length > 0 && (
        <div className="work-calculation">
          <strong>已保存版本的核算</strong>
          {calculation.parameters.map((p) => (
            <p key={p.key}>
              {p.label}：{p.computed} {p.unit}
            </p>
          ))}
          {calculation.checks.map((c) => (
            <p key={c.key}>
              {c.title}：{c.passed ? "符合" : "不符合"}
            </p>
          ))}
        </div>
      )}
    </details>
  );
}
