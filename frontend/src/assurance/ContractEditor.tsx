import { Field } from "../components/ui";
import type { WorkContract } from "./types";

export function ContractEditor({
  value,
  sop,
  onChange,
  unsupported,
}: {
  value?: WorkContract;
  sop: string;
  onChange: (v: WorkContract) => void;
  unsupported?: boolean;
}) {
  const contract: WorkContract = value ?? {
    version: 1,
    mode: "off",
    checkpoints: [],
  };
  return (
    <details className="work-contract">
      <summary>执行方式与检查点</summary>
      <p className="muted">
        检查可观察的产物和依据。现实实测和人工验收另行记录。
      </p>
      <Field
        label="启用工作检查"
        help="自适应模式用于复杂任务和带来源的任务；简短问答跳过。历史执行继续使用冻结时的规则。"
      >
        <select
          value={contract.mode}
          onChange={(e) =>
            onChange({
              ...contract,
              mode: e.target.value as WorkContract["mode"],
            })
          }
        >
          <option value="off">关闭（兼容旧流程）</option>
          <option value="adaptive" disabled={unsupported}>
            自适应
          </option>
          <option value="required" disabled={unsupported}>
            每次执行
          </option>
        </select>
      </Field>
      {unsupported && (
        <p className="muted">
          当前编码执行器尚不支持结构化工作回执；请使用模型运行时。
        </p>
      )}
      {contract.mode !== "off" && (
        <>
          <button
            type="button"
            className="button secondary small"
            onClick={() =>
              onChange({
                ...contract,
                checkpoints: sop
                  .split(/\n+/)
                  .map((s) => s.trim())
                  .filter(Boolean)
                  .slice(0, 20)
                  .map((title, i) => ({
                    key: `step_${i + 1}`,
                    title: title.slice(0, 500),
                    kind: "preference",
                    required: false,
                  })),
              })
            }
          >
            从 SOP 生成检查点草案
          </button>
          <p className="muted">
            草案默认是建议。确认哪些确实是硬要求后，勾选“必须完成”。
          </p>
          {contract.checkpoints.map((point, i) => (
            <div className="work-checkpoint" key={point.key}>
              <input
                aria-label={`检查点${i + 1}`}
                value={point.title}
                maxLength={500}
                onChange={(e) =>
                  onChange({
                    ...contract,
                    checkpoints: contract.checkpoints.map((p, n) =>
                      n === i ? { ...p, title: e.target.value } : p,
                    ),
                  })
                }
              />
              <label>
                <input
                  type="checkbox"
                  checked={point.required}
                  onChange={(e) =>
                    onChange({
                      ...contract,
                      checkpoints: contract.checkpoints.map((p, n) =>
                        n === i
                          ? {
                              ...p,
                              required: e.target.checked,
                              kind: e.target.checked
                                ? "obligation"
                                : "preference",
                            }
                          : p,
                      ),
                    })
                  }
                />
                必须完成
              </label>
              <button
                type="button"
                className="button ghost small"
                aria-label={`移除检查点${i + 1}`}
                onClick={() =>
                  onChange({
                    ...contract,
                    checkpoints: contract.checkpoints.filter((_, n) => n !== i),
                  })
                }
              >
                移除
              </button>
            </div>
          ))}
          <button
            type="button"
            className="button secondary small"
            disabled={contract.checkpoints.length >= 20}
            onClick={() =>
              onChange({
                ...contract,
                checkpoints: [
                  ...contract.checkpoints,
                  {
                    key: `cp_${crypto.randomUUID().slice(0, 12)}`,
                    title: "",
                    kind: "preference",
                    required: false,
                  },
                ],
              })
            }
          >
            添加检查点
          </button>
        </>
      )}
    </details>
  );
}
