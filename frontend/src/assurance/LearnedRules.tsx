import type { LearnedRule } from "./types";
import type { TaskLocation } from "../conversations/types";

export function LearnedRules({
  value,
  onChange,
  onOpenTask,
}: {
  value: LearnedRule[];
  onChange: (v: LearnedRule[]) => void;
  onOpenTask: (v: TaskLocation) => void;
}) {
  if (!value.length) return null;
  return (
    <details className="work-contract">
      <summary>已采纳经验（{value.length}）</summary>
      <p className="muted">
        匹配任务或项目范围时才会装载。移除后保存角色新版本即可停用。
      </p>
      {value.map((rule, i) => (
        <div className="work-entry" key={rule.id}>
          <strong>
            经验 {i + 1} ·{" "}
            {
              { task: "仅原任务", project: "仅指定项目", role: "该角色通用" }[
                rule.scope_kind
              ]
            }
          </strong>
          <div>
            <button
              type="button"
              className="button secondary small"
              onClick={() =>
                onOpenTask({
                  kind: rule.source_conversation_kind ?? "workspace",
                  conversation_id: rule.source_conversation_id,
                })
              }
            >
              查看来源
            </button>
            <button
              type="button"
              className="button ghost small"
              onClick={() => onChange(value.filter((p) => p.id !== rule.id))}
            >
              移除经验
            </button>
          </div>
        </div>
      ))}
    </details>
  );
}
