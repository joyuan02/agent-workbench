import { ErrorNote, Markdown } from "../components/ui";
import { useQuery } from "../hooks";
import type { Skill } from "../types";
import type { Calculation, WorkStep } from "./types";

export function WorkEvidence({
  step,
  skills,
}: {
  step: WorkStep;
  skills: Skill[];
}) {
  const q = step.validation;
  if (!q) return null;
  return (
    <>
      {q.skill_results?.map((s) => (
        <details key={s.skill_id}>
          <summary>
            {skills.find((m) => m.id === s.skill_id)?.name ?? "本轮方法"} ·{" "}
            {s.status === "applied" ? "应用依据已记录" : "保留方法限制"}
          </summary>
          <p>{s.evidence || s.reason}</p>
        </details>
      ))}
      {q.calculations?.map((c) => (
        <details key={c.id}>
          <summary>程序核算 · {c.purpose}</summary>
          <CalculationView result={c.result} />
        </details>
      ))}
    </>
  );
}
function CalculationView({ result }: { result: Calculation }) {
  return (
    <div className="work-calculation">
      <p className="muted">以下验证给定参数上的运算关系；参数来源仍需核对。</p>
      {result.parameters.map((p) => (
        <p key={p.key}>
          {p.label}：{p.computed} {p.unit}
        </p>
      ))}
      {result.checks.map((c) => (
        <p key={c.key} className={c.passed ? undefined : "work-warning"}>
          {c.title}：{c.passed ? "符合" : "不符合"}
        </p>
      ))}
    </div>
  );
}
export function WorkDraft({ stepId }: { stepId: string }) {
  const draft = useQuery<{ body: string; meaning: string }>(
    `/assurance/steps/${stepId}/draft`,
  );
  return (
    <>
      <ErrorNote message={draft.error} />
      <p className="muted">{draft.data?.meaning}</p>
      <Markdown content={draft.data?.body ?? "读取草稿…"} />
    </>
  );
}
