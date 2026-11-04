import { Field } from "../components/ui";
const questionStates: Record<string, string> = {
  open: "待处理",
  answered: "已回应，待核验",
  needs_revision: "需要修订",
  pending_verification: "等待现实验证",
  disputed: "有分歧",
  closed: "已关闭",
  not_applicable: "质询不成立／不适用",
  accepted_risk: "用户接受风险",
};
import { field, uid } from "./NotebookFields";
import type { Notebook, WorkSummary } from "./types";
export function QuestionsEditor({
  data,
  setData,
  results,
  reviewQuestions,
}: {
  data: Notebook;
  setData: (data: Notebook) => void;
  results: WorkSummary["executions"];
  reviewQuestions: WorkSummary["review_questions"];
}) {
  return (
    <details>
      <summary>问题与争议台账（{data.questions.length}）</summary>
      {data.questions.map((q, i) => (
        <div className="work-entry" key={q.key}>
          <div className="work-pair">
            <Field label="稳定编号">
              <input
                value={q.key}
                onChange={(e) =>
                  setData({
                    ...data,
                    questions: data.questions.map((p, n) =>
                      n === i ? { ...p, key: e.target.value } : p,
                    ),
                  })
                }
              />
            </Field>
            <Field label="对应主张">
              <input
                value={q.claim}
                onChange={(e) =>
                  setData({
                    ...data,
                    questions: data.questions.map((p, n) =>
                      n === i ? { ...p, claim: e.target.value } : p,
                    ),
                  })
                }
              />
            </Field>
          </div>
          {field("原文", q.original, (v) =>
            setData({
              ...data,
              questions: data.questions.map((p, n) =>
                n === i ? { ...p, original: v } : p,
              ),
            }),
          )}
          {field("质询", q.question, (v) =>
            setData({
              ...data,
              questions: data.questions.map((p, n) =>
                n === i ? { ...p, question: v } : p,
              ),
            }),
          )}
          {field("什么结果可以解决", q.resolution, (v) =>
            setData({
              ...data,
              questions: data.questions.map((p, n) =>
                n === i ? { ...p, resolution: v } : p,
              ),
            }),
          )}
          <Field label="处置状态">
            <select
              value={q.status}
              onChange={(e) =>
                setData({
                  ...data,
                  questions: data.questions.map((p, n) =>
                    n === i
                      ? {
                          ...p,
                          status: e.target.value,
                          owner_decision: true,
                          decision_for_artifact_id:
                            p.source_artifact_id ?? null,
                        }
                      : p,
                  ),
                })
              }
            >
              {Object.entries(questionStates).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          {field("处置依据（关闭、否定质询或接受风险时必填）", q.basis, (v) =>
            setData({
              ...data,
              questions: data.questions.map((p, n) =>
                n === i ? { ...p, basis: v } : p,
              ),
            }),
          )}
          <Field label="阻塞哪个阶段（可留空）">
            <input
              value={q.blocks_stage}
              onChange={(e) =>
                setData({
                  ...data,
                  questions: data.questions.map((p, n) =>
                    n === i ? { ...p, blocks_stage: e.target.value } : p,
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
                questions: data.questions.filter((_, n) => n !== i),
              })
            }
          >
            移除问题
          </button>
        </div>
      ))}
      <button
        type="button"
        className="button secondary small"
        onClick={() =>
          setData({
            ...data,
            questions: [
              ...data.questions,
              {
                key: uid("Q_"),
                claim: "",
                original: "",
                question: "待核对问题",
                resolution: "",
                status: "open",
                basis: "",
                blocks_stage: data.target_stage,
                verification: "not_verified",
              },
            ],
          })
        }
      >
        添加问题
      </button>
      <button
        type="button"
        className="button secondary small"
        onClick={() => {
          const incoming = [
            ...new Map(
              [
                ...(results[0]?.steps.flatMap(
                  (s) => s.validation?.questions ?? [],
                ) ?? []),
                ...reviewQuestions,
              ].map((q) => [q.key, q]),
            ).values(),
          ];
          setData({
            ...data,
            questions: [
              ...data.questions.map((previous) => {
                const updated = incoming.find((q) => q.key === previous.key);
                return updated?.source_artifact_id &&
                  previous.source_artifact_id &&
                  updated.source_artifact_id !== previous.source_artifact_id
                  ? updated
                  : previous;
              }),
              ...incoming.filter(
                (q) => !data.questions.some((p) => p.key === q.key),
              ),
            ],
          });
        }}
      >
        同步最新问题与版本
      </button>
    </details>
  );
}
