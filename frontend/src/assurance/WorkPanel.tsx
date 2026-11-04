import { useState } from "react";
import { post } from "../api";
import { ErrorNote, Field, Modal } from "../components/ui";
import { useQuery } from "../hooks";
import type { Agent, Skill } from "../types";
import { NotebookEditor } from "./NotebookEditor";
import { ComparisonPanel } from "./ComparisonPanel";
import { FinalizeRevision } from "./FinalizeRevision";
import { WorkEvidence, WorkDraft } from "./WorkEvidence";
import type { WorkSummary } from "./types";

const labels: Record<string, string> = {
  planned: "方法已选择",
  needs_input: "等待补充资料或要求",
  submitted: "已提交检查",
  legacy: "历史流程／本轮未启用",
  checks_passed: "明确规则检查通过",
  partial: "部分完成",
  needs_revision: "需要修订",
  needs_evidence: "等待证据",
  addressed: "有产物依据",
  pending: "未完成",
  not_applicable: "本轮不适用",
};
export function WorkPanel({
  conversationId,
  ownerAgentId,
  onChanged,
}: {
  conversationId: string;
  ownerAgentId?: string | null;
  onChanged: () => void;
}) {
  const query = useQuery<WorkSummary>(
    `/assurance/conversations/${conversationId}`,
    5000,
  );
  const skills = useQuery<Skill[]>("/skills");
  const agents = useQuery<Agent[]>("/agents");
  const [tab, setTab] = useState("progress");
  const [replay, setReplay] = useState<string>();
  const [draftStep, setDraftStep] = useState<string>();
  const [review, setReview] = useState<string>();
  const [reviewAgent, setReviewAgent] = useState(ownerAgentId ?? "");
  const [reviewAction, setReviewAction] = useState("review");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const changed = () => {
    query.refresh();
    onChanged();
  };
  const arrange = async () => {
    if (!review || !reviewAgent) return;
    setBusy(true);
    setError(undefined);
    try {
      await post(`/assurance/conversations/${conversationId}/review`, {
        artifact_id: review,
        agent_id: reviewAgent,
        action: reviewAction,
      });
      setReview(undefined);
      changed();
    } catch (e) {
      setError(e instanceof Error ? e.message : "安排失败");
    } finally {
      setBusy(false);
    }
  };
  const data = query.data;
  return (
    <div className="work-panel">
      <ErrorNote message={query.error} />
      <nav className="work-tabs" aria-label="工作检查">
        <button
          onClick={() => setTab("progress")}
          aria-pressed={tab === "progress"}
        >
          执行回执
        </button>
        <button
          onClick={() => setTab("notebook")}
          aria-pressed={tab === "notebook"}
        >
          工作台账
        </button>
        <button
          onClick={() => setTab("compare")}
          aria-pressed={tab === "compare"}
        >
          成对评估
        </button>
      </nav>
      {data && tab === "progress" && (
        <>
          <p className="muted">
            检查工作结构和可观察的依据；方法装载、模型判断、现实验证和人工验收分别记录。
          </p>
          <p>
            当前生成：
            {data.executions[0]?.steps.some((s) => s.artifact_id)
              ? "已生成成果"
              : "尚无成果"}{" "}
            · 已采纳：
            {data.notebook.data.adopted_artifact_id ? "有指定定稿" : "尚未采纳"}
          </p>
          {!!data.review_questions?.length && (
            <details>
              <summary>复核链问题（{data.review_questions.length}）</summary>
              {data.review_questions.map((q) => (
                <p key={q.key}>
                  {q.key}：{q.question}
                </p>
              ))}
              <button
                className="button secondary small"
                onClick={() => setTab("notebook")}
              >
                到工作台账逐项处置
              </button>
            </details>
          )}
          {data.executions.length === 0 && (
            <p className="muted">首次运行后显示方法选择与交付检查。</p>
          )}
          {data.executions.map((execution, i) => (
            <details className="work-entry" key={execution.id} open={i === 0}>
              <summary>
                {i === 0 ? "最新一轮" : "较早执行"} ·{" "}
                {new Date(execution.created_at * 1000).toLocaleString()}
              </summary>
              <p>
                引用资料 {execution.reference_count} 项；所需上游{" "}
                {execution.coverage.provided}/{execution.coverage.required}{" "}
                齐备。
              </p>
              {execution.parameter_stale && (
                <p className="work-warning">
                  基准参数已有更新，此轮成果仍依据先前快照；采纳前请重新核对。
                </p>
              )}
              {!execution.coverage.complete && (
                <p className="work-warning">
                  尚缺：
                  {execution.coverage.missing_task_ids
                    .map(
                      (id) =>
                        data.source_choices.find((c) => c.id === id)?.title ??
                        "来源任务",
                    )
                    .join("、")}
                  。现有资料可形成部分评议。
                </p>
              )}
              {execution.steps.map((step) => (
                <div key={step.key} className="work-step">
                  <strong>{labels[step.work_state] ?? step.work_state}</strong>
                  {step.work_state !== "submitted" && (
                    <ErrorNote message={step.last_feedback?.message} />
                  )}
                  {step.followup?.message && (
                    <p className="muted">复核进度：{step.followup.message}</p>
                  )}
                  {step.plan && (
                    <>
                      <p>{step.plan.approach}</p>
                      {step.plan.skills.map((decision) => (
                        <p key={decision.skill_id}>
                          {skills.data?.find((s) => s.id === decision.skill_id)
                            ?.name ?? "绑定方法"}
                          ：{decision.use ? "本轮使用" : "本轮跳过"} ·{" "}
                          {decision.reason}
                          {step.loaded_skill_ids.includes(decision.skill_id)
                            ? " · 完整入口已装载"
                            : ""}
                        </p>
                      ))}
                    </>
                  )}
                  {step.validation && (
                    <>
                      <p>
                        {labels[step.validation.status] ??
                          step.validation.status}
                      </p>
                      {step.validation.checkpoint_results.map((c) => (
                        <details key={c.key}>
                          <summary>
                            {c.key} · {labels[c.status] ?? c.status}
                          </summary>
                          <p>{c.evidence || "尚无产物依据"}</p>
                        </details>
                      ))}
                      {!!step.validation.blocking_questions.length && (
                        <p className="work-warning">
                          未解除阻塞：
                          {step.validation.blocking_questions.join("、")}
                        </p>
                      )}
                    </>
                  )}
                  <WorkEvidence step={step} skills={skills.data ?? []} />
                  {step.draft_available && step.work_state !== "submitted" && (
                    <button
                      className="button secondary small"
                      onClick={() => setDraftStep(step.step_id)}
                    >
                      查看待修正草稿
                    </button>
                  )}
                  {step.artifact_id && (
                    <button
                      className="button secondary small"
                      onClick={() => {
                        setReview(step.artifact_id);
                        setError(undefined);
                      }}
                    >
                      安排复核／修订
                    </button>
                  )}
                </div>
              ))}
              {["succeeded", "partial", "failed", "cancelled"].includes(
                execution.status,
              ) && (
                <button
                  className="button secondary small"
                  onClick={() => setReplay(execution.id)}
                >
                  沿用资料重新分析
                </button>
              )}
            </details>
          ))}
          <FinalizeRevision
            conversationId={conversationId}
            data={data}
            onChanged={changed}
          />
        </>
      )}
      {data && tab === "notebook" && (
        <NotebookEditor
          key={`${conversationId}-${data.notebook.revision}`}
          conversationId={conversationId}
          initial={data.notebook}
          sources={data.source_choices}
          results={data.executions}
          kind={data.kind}
          reviewQuestions={data.review_questions ?? []}
          onSaved={changed}
        />
      )}
      {data && tab === "compare" && (
        <ComparisonPanel
          conversationId={conversationId}
          executionId={data.executions[0]?.id}
          ownerAgentId={ownerAgentId}
        />
      )}
      {draftStep && (
        <Modal title="待修正草稿" wide onClose={() => setDraftStep(undefined)}>
          <WorkDraft stepId={draftStep} />
        </Modal>
      )}
      {replay && (
        <ReanalysisDialog
          conversationId={conversationId}
          executionId={replay}
          onClose={() => setReplay(undefined)}
          onSaved={() => {
            setReplay(undefined);
            changed();
          }}
        />
      )}
      {review && (
        <Modal
          title="建立下一轮复核或修订"
          onClose={() => setReview(undefined)}
        >
          <p className="muted">
            创建新的子任务，引用指定成果版本；原任务和旧成果继续保留。
          </p>
          <Field label="执行智能体">
            <select
              value={reviewAgent}
              onChange={(e) => setReviewAgent(e.target.value)}
            >
              <option value="">请选择</option>
              {agents.data?.map((a) => (
                <option value={a.id} key={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="下一步">
            <select
              value={reviewAction}
              onChange={(e) => setReviewAction(e.target.value)}
            >
              <option value="review">独立复核</option>
              <option value="revise">按问题修订</option>
            </select>
          </Field>
          <ErrorNote message={error} />
          <button
            className="button primary"
            disabled={busy || !reviewAgent}
            onClick={() => void arrange()}
          >
            创建并开始
          </button>
        </Modal>
      )}
    </div>
  );
}

function ReanalysisDialog({
  conversationId,
  executionId,
  onClose,
  onSaved,
}: {
  conversationId: string;
  executionId: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [mode, setMode] = useState("original");
  const [content, setContent] = useState(
    "重新独立分析原始资料，排除上一轮答案。",
  );
  const [partial, setPartial] = useState(false);
  const [currentNotebook, setCurrentNotebook] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [key] = useState(() => crypto.randomUUID());
  const start = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await post(
        `/assurance/conversations/${conversationId}/reanalyze`,
        {
          execution_id: executionId,
          mode,
          content,
          allow_partial: partial,
          use_current_notebook: currentNotebook,
        },
        { "Idempotency-Key": key },
      );
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : "重新分析失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="重新分析资料" onClose={onClose}>
      <Field label="资料范围">
        <select value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="original">沿用原资料快照</option>
          <option value="latest">更新已选来源的成果和项目背景</option>
          <option value="new">清空原引用，仅使用本轮补充</option>
        </select>
      </Field>
      <p className="muted">
        排除助手旧答案，保留原轮用户要求。原资料模式保留引用、附件及背景；更新模式只更新已选成果和背景，附件保持原版本。清空引用时使用本轮补充为目标，仍保留任务及项目背景；台账由下方开关决定。智能体使用当前版本。
      </p>
      <Field label="本轮补充要求">
        <textarea
          rows={4}
          maxLength={20000}
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
      </Field>
      <label className="work-choice">
        <input
          type="checkbox"
          checked={currentNotebook}
          onChange={(e) => setCurrentNotebook(e.target.checked)}
        />
        采用当前工作台账（参数、问题和复核安排）
      </label>
      <label className="work-choice">
        <input
          type="checkbox"
          checked={partial}
          onChange={(e) => setPartial(e.target.checked)}
        />
        资料未齐时，仅评议现有资料并标明缺口
      </label>
      <ErrorNote message={error} />
      <button
        className="button primary"
        disabled={busy || !content.trim()}
        onClick={() => void start()}
      >
        {busy ? "准备中…" : "开始重新分析"}
      </button>
    </Modal>
  );
}
