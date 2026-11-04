import { Field } from "../components/ui";
import { field, uid } from "./NotebookFields";
import type { Notebook, WorkSummary } from "./types";

export function ClaimsEditor({
  data,
  setData,
  results,
}: {
  data: Notebook;
  setData: (v: Notebook) => void;
  results: WorkSummary["executions"];
}) {
  const claims = data.claims ?? [];
  return (
    <details>
      <summary>主张台账 C（{claims.length}）</summary>
      <p className="muted">
        主张使用稳定编号；修订或撤回保留原因。来源支持和现实验证分别判断。
      </p>
      {claims.map((c, i) => (
        <div className="work-entry" key={c.key}>
          <Field label="主张编号">
            <input
              value={c.key}
              onChange={(e) =>
                setData({
                  ...data,
                  claims: claims.map((p, n) =>
                    n === i ? { ...p, key: e.target.value } : p,
                  ),
                })
              }
            />
          </Field>
          {field("主张", c.text, (v) =>
            setData({
              ...data,
              claims: claims.map((p, n) => (n === i ? { ...p, text: v } : p)),
            }),
          )}
          <Field label="主张类型">
            <select
              value={c.kind}
              onChange={(e) =>
                setData({
                  ...data,
                  claims: claims.map((p, n) =>
                    n === i
                      ? { ...p, kind: e.target.value as typeof c.kind }
                      : p,
                  ),
                })
              }
            >
              <option value="reported_fact">引用的事实（仍需核对来源）</option>
              <option value="inference">推断</option>
              <option value="assumption">假设</option>
            </select>
          </Field>
          {field("依据", c.basis, (v) =>
            setData({
              ...data,
              claims: claims.map((p, n) => (n === i ? { ...p, basis: v } : p)),
            }),
          )}
          <Field label="主张状态">
            <select
              value={c.status}
              onChange={(e) =>
                setData({
                  ...data,
                  claims: claims.map((p, n) =>
                    n === i
                      ? { ...p, status: e.target.value as typeof c.status }
                      : p,
                  ),
                })
              }
            >
              <option value="active">保留</option>
              <option value="revised">已修订</option>
              <option value="withdrawn">已撤回</option>
            </select>
          </Field>
          {field("修改原因", c.change_reason, (v) =>
            setData({
              ...data,
              claims: claims.map((p, n) =>
                n === i ? { ...p, change_reason: v } : p,
              ),
            }),
          )}
        </div>
      ))}
      <button
        type="button"
        className="button secondary small"
        onClick={() =>
          setData({
            ...data,
            claims: [
              ...claims,
              {
                key: uid("C_"),
                text: "新主张",
                kind: "inference",
                status: "active",
                basis: "",
                change_reason: "",
              },
            ],
          })
        }
      >
        添加主张
      </button>
      <button
        type="button"
        className="button secondary small"
        onClick={() => {
          const incoming =
            results[0]?.steps.flatMap((s) => s.validation?.claims ?? []) ?? [];
          setData({
            ...data,
            claims: [
              ...claims,
              ...incoming.filter((c) => !claims.some((p) => p.key === c.key)),
            ],
          });
        }}
      >
        纳入本轮新主张
      </button>
    </details>
  );
}
