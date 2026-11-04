import { Field } from "../components/ui";
import { field, uid } from "./NotebookFields";
import type { Notebook, WorkSummary } from "./types";
export function ExperiencesEditor({
  data,
  setData,
  results,
}: {
  data: Notebook;
  setData: (data: Notebook) => void;
  results: WorkSummary["executions"];
}) {
  return (
    <details>
      <summary>复盘与经验候选（{data.experiences.length}）</summary>
      <p className="muted">
        候选需核对来源后采纳。采纳的经验用于本任务后续执行；不会自动改写智能体指令。自然语言失效条件需人工核对，条件变化后请撤回。
      </p>
      {data.experiences.map((e, i) => (
        <div className="work-entry" key={e.key}>
          {field("经验", e.lesson, (v) =>
            setData({
              ...data,
              experiences: data.experiences.map((p, n) =>
                n === i ? { ...p, lesson: v } : p,
              ),
            }),
          )}
          {field("依据", e.basis, (v) =>
            setData({
              ...data,
              experiences: data.experiences.map((p, n) =>
                n === i ? { ...p, basis: v } : p,
              ),
            }),
          )}
          <Field label="经验适用范围">
            <select
              value={e.scope}
              onChange={(event) =>
                setData({
                  ...data,
                  experiences: data.experiences.map((p, n) =>
                    n === i ? { ...p, scope: event.target.value } : p,
                  ),
                })
              }
            >
              <option value="仅本任务">仅本任务</option>
              <option value="本项目">该角色在本项目内使用</option>
              <option value="该角色通用">推广为该角色通用经验</option>
            </select>
          </Field>
          <Field label="采纳状态">
            <select
              value={e.status}
              onChange={(event) =>
                setData({
                  ...data,
                  experiences: data.experiences.map((p, n) =>
                    n === i
                      ? {
                          ...p,
                          status: event.target.value as typeof e.status,
                        }
                      : p,
                  ),
                })
              }
            >
              <option value="candidate">待验证候选</option>
              <option value="adopted">采纳</option>
              <option value="withdrawn">撤回</option>
            </select>
          </Field>
          {field("何时失效", e.expires_when, (v) =>
            setData({
              ...data,
              experiences: data.experiences.map((p, n) =>
                n === i ? { ...p, expires_when: v } : p,
              ),
            }),
          )}
        </div>
      ))}
      <button
        type="button"
        className="button secondary small"
        onClick={() => {
          const lessons =
            results[0]?.steps.flatMap((s) =>
              (s.report.lessons ?? []).map((lesson) => ({
                key: uid("lesson_"),
                lesson,
                scope: "仅本任务",
                basis: `来源：成果 ${s.artifact_id ?? "尚未发布"}`,
                status: "candidate" as const,
                expires_when: "条件变化时重新核验",
              })),
            ) ?? [];
          setData({
            ...data,
            experiences: [
              ...data.experiences,
              ...lessons.filter(
                (e) => !data.experiences.some((p) => p.lesson === e.lesson),
              ),
            ].slice(0, 40),
          });
        }}
      >
        提取最新一轮复盘候选
      </button>
    </details>
  );
}
