import { ExperiencesEditor } from "./ExperiencesEditor";
import { ClaimsEditor } from "./ClaimsEditor";
import { ImprovementEditor } from "./ImprovementEditor";
import { QuestionsEditor } from "./QuestionsEditor";
import { ParametersEditor } from "./ParametersEditor";
import { useState } from "react";
import { request } from "../api";
import { useQuery } from "../hooks";
import type { Agent } from "../types";
import { ErrorNote, Field } from "../components/ui";
import type { Notebook, WorkSummary } from "./types";

export function NotebookEditor({
  conversationId,
  initial,
  sources,
  results,
  kind,
  reviewQuestions,
  onSaved,
}: {
  conversationId: string;
  initial: WorkSummary["notebook"];
  sources: WorkSummary["source_choices"];
  results: WorkSummary["executions"];
  kind: WorkSummary["kind"];
  reviewQuestions: WorkSummary["review_questions"];
  onSaved: () => void;
}) {
  const [data, setData] = useState<Notebook>(() =>
    structuredClone(initial.data),
  );
  const [busy, setBusy] = useState(false);
  const agents = useQuery<Agent[]>("/agents");
  const [error, setError] = useState<string>();
  const save = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await request(`/assurance/conversations/${conversationId}/notebook`, {
        method: "PUT",
        body: JSON.stringify({ expected_revision: initial.revision, data }),
      });
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  const artifacts = results.flatMap((execution, i) =>
    execution.steps
      .filter((s) => s.artifact_id)
      .map((s) => ({
        id: s.artifact_id!,
        label: `${i === 0 ? "最新一轮" : `较早第${i}轮`} · ${new Date(execution.created_at * 1000).toLocaleString()} · ${s.key}`,
      })),
  );
  return (
    <div className="work-form">
      <p className="muted">
        工作记录 v{initial.revision}。保存后用于新运行；旧执行保留原版本。
      </p>
      <details>
        <summary>所需上游资料（{data.required_task_ids.length}）</summary>
        <label className="work-choice">
          <input
            type="checkbox"
            checked={data.allow_partial_sources ?? false}
            onChange={(e) =>
              setData({ ...data, allow_partial_sources: e.target.checked })
            }
          />
          允许资料不齐时生成部分评议
        </label>
        <p className="muted">
          用于检查是否漏读。请同时在任务的引用输入中选择对应成果；勾选要求不会扩大可见范围。
        </p>
        {sources.map((source) => (
          <label className="work-choice" key={source.id}>
            <input
              type="checkbox"
              checked={data.required_task_ids.includes(source.id)}
              onChange={(e) =>
                setData({
                  ...data,
                  required_task_ids: e.target.checked
                    ? [...data.required_task_ids, source.id]
                    : data.required_task_ids.filter((i) => i !== source.id),
                })
              }
            />
            {source.task_code} {source.title}
          </label>
        ))}
      </details>
      <Field label="本轮要达到的阶段">
        <input
          value={data.target_stage}
          maxLength={100}
          onChange={(e) => setData({ ...data, target_stage: e.target.value })}
        />
      </Field>
      <details hidden={kind !== "workspace"}>
        <summary>自动复核与修订</summary>
        <p className="muted">
          开启后，只对新运行自动建立独立子任务，读取原资料并生成成果。需使用开启工作检查的真实模型角色。需要现实证据、用户更新台账、任务验收或没有新内容时停止。
        </p>
        <label className="work-choice">
          <input
            type="checkbox"
            checked={data.auto_review ?? false}
            onChange={(e) =>
              setData({ ...data, auto_review: e.target.checked })
            }
          />
          启用复核闭环
        </label>
        {data.auto_review && (
          <>
            <Field label="复核智能体">
              <select
                value={data.review_agent_id ?? ""}
                onChange={(e) =>
                  setData({ ...data, review_agent_id: e.target.value || null })
                }
              >
                <option value="">请选择</option>
                {agents.data?.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="修订智能体">
              <select
                value={data.revision_agent_id ?? ""}
                onChange={(e) =>
                  setData({
                    ...data,
                    revision_agent_id: e.target.value || null,
                  })
                }
              >
                <option value="">使用任务负责人</option>
                {agents.data?.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="最多独立复核轮次">
              <select
                value={data.max_review_cycles ?? 1}
                onChange={(e) =>
                  setData({
                    ...data,
                    max_review_cycles: Number(e.target.value),
                  })
                }
              >
                {[1, 2, 3].map((n) => (
                  <option value={n} key={n}>
                    {n} 轮
                  </option>
                ))}
              </select>
            </Field>
          </>
        )}
      </details>
      <ClaimsEditor data={data} setData={setData} results={results} />
      {kind === "workspace" && (
        <label className="work-choice">
          <input
            type="checkbox"
            checked={data.share_project_parameters ?? false}
            onChange={(e) =>
              setData({ ...data, share_project_parameters: e.target.checked })
            }
          />
          作为该项目的共享基准参数源（只共享参数与核算关系）
        </label>
      )}
      {!!initial.shared_sources?.length && (
        <p className="muted">
          继承共享基准：
          {initial.shared_sources
            .map((s) => `${s.title} · v${s.revision}`)
            .join("、")}
          。基准数值请在来源任务修改，新情景使用新编号。
        </p>
      )}
      <ParametersEditor
        data={data}
        setData={setData}
        calculation={initial.calculation}
        inheritedKeys={initial.inherited_parameter_keys ?? []}
        inheritedChecks={initial.inherited_check_keys ?? []}
      />
      <QuestionsEditor
        data={data}
        setData={setData}
        results={results}
        reviewQuestions={reviewQuestions}
      />
      <ExperiencesEditor data={data} setData={setData} results={results} />
      <Field label="已采纳定稿">
        <select
          value={data.adopted_artifact_id ?? ""}
          onChange={(e) =>
            setData({ ...data, adopted_artifact_id: e.target.value || null })
          }
        >
          <option value="">尚未采纳</option>
          {artifacts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.label}
            </option>
          ))}
        </select>
      </Field>
      <ErrorNote message={error} />
      <button
        type="button"
        className="button primary"
        disabled={busy}
        onClick={() => void save()}
      >
        {busy ? "保存并检查中…" : "保存工作记录并核算"}
      </button>
      <ImprovementEditor
        conversationId={conversationId}
        notebook={initial}
        disabled={JSON.stringify(data) !== JSON.stringify(initial.data)}
        onChanged={onSaved}
      />
    </div>
  );
}
