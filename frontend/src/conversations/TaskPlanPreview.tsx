import { useEffect, useState } from "react";
import { post } from "../api";
import type { Conversation, Plan } from "./types";
import { executionMode } from "./ExecutionPolicy";

export function TaskPlanPreview({ task }: { task: Conversation }) {
  const [plan, setPlan] = useState<Plan>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    let active = true;
    setPlan(undefined);
    setError(undefined);
    const timer = setTimeout(() => {
      void post<Plan>("/conversations/" + task.id + "/plan", {
        content: task.description || task.title,
        mentions: task.description_mentions,
        max_calls: task.run_settings.max_calls ?? 12,
        execution_mode: executionMode(task.run_settings),
        steps: task.run_settings.steps ?? [],
      })
        .then((value) => {
          if (active) setPlan(value);
        })
        .catch((cause) => {
          if (active)
            setError(cause instanceof Error ? cause.message : "无法解析安排");
        });
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [task.id, task.revision]);
  const groups = plan
    ? [...new Set(plan.steps.map((s) => s.ordinal))]
        .map((level) =>
          plan.steps
            .filter((s) => s.ordinal === level && !s.gate)
            .map((s) => s.name)
            .join(" / "),
        )
        .filter(Boolean)
    : [];
  return (
    <div className="task-plan-preview" aria-label="任务安排">
      {plan?.warnings?.map((warning, index) => (
        <p className="notice" key={warning.code + index}>
          {warning.message}
        </p>
      ))}
      {plan?.input_preview && (
        <details className="input-preview">
          <summary>计划输入版本</summary>
          <p>
            任务描述 v{plan.input_preview.conversation_revision} · 记忆{" "}
            {plan.input_preview.memory_revision === null
              ? "无"
              : "v" + plan.input_preview.memory_revision}{" "}
            · 显式引用 {plan.input_preview.reference_ids.length} 份
          </p>
          {plan.input_preview.roles.map((r) => (
            <p key={r.agent_version_id}>
              {r.name} · {r.agent_version_id.slice(0, 8)} · Skill{" "}
              {r.skill_version_ids.length} 份
            </p>
          ))}
          <small>开始执行时冻结实际版本，可在运行记录查看。</small>
        </details>
      )}
      {groups.length ? (
        groups.join(" → ")
      ) : error ? (
        <details>
          <summary>需要补充执行安排</summary>
          <span>{error}</span>
        </details>
      ) : (
        ""
      )}
    </div>
  );
}
