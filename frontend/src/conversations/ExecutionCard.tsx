import { CallBreakdown } from "./CallBreakdown";
import { CapabilityOperations } from "../framework/CapabilityOperations";
import { ExecutionNavigation } from "../framework/MessageNavigation";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { DeliveryDialog } from "./DeliveryDialog";
import { OperationsList } from "../permissions/OperationsList";
import type { Operation } from "../permissions/types";
import { useState } from "react";
import { Check, ChevronDown, Loader2 } from "lucide-react";
import { useExecutionAction } from "./useExecutionAction";
import { StepDiagnostics } from "./StepDiagnostics";
import { StepRecovery } from "./StepRecovery";
import { ContextModal } from "../components/ContextModal";
import { ErrorNote, Status, Modal } from "../components/ui";
import { WorkPanel } from "../assurance/WorkPanel";
import type { Execution, PlanStep, TaskStage } from "./types";
import { ContinueExecution, durationLabel } from "./ExecutionPolicy";

const labels: Record<string, string> = {
  pending: "等待",
  running: "执行中",
  succeeded: "完成",
  failed: "失败",
  skipped: "跳过",
};
export function StepList({ steps }: { steps: PlanStep[] }) {
  const levels = [...new Set(steps.map((s) => s.ordinal))];
  return (
    <div className="plan-stages">
      {levels.map((level, index) => (
        <div className="plan-stage" key={level}>
          <span className="plan-level">{index + 1}</span>
          <div>
            {steps
              .filter((s) => s.ordinal === level)
              .map((s) => (
                <div
                  className={"plan-person step-" + (s.status || "pending")}
                  key={s.key}
                >
                  {s.status === "succeeded" ? (
                    <Check size={13} />
                  ) : s.status === "running" ? (
                    <Loader2 size={13} className="spin" />
                  ) : (
                    <span className="step-dot" />
                  )}
                  <strong>{s.gate ? "条件判断" : s.name}</strong>
                  <span>{s.status ? labels[s.status] || s.status : ""}</span>
                  <small title={s.instruction}>{s.instruction}</small>
                </div>
              ))}
          </div>
          {steps.filter((s) => s.ordinal === level).length > 1 && (
            <small>并行</small>
          )}
        </div>
      ))}
    </div>
  );
}
export function ExecutionCard({
  execution,
  taskStage,
  onChanged,
  operations = [],
  showNavigation = true,
  conversationId,
  ownerAgentId,
}: {
  execution: Execution;
  taskStage?: TaskStage;
  operations?: Operation[];
  showNavigation?: boolean;
  conversationId?: string;
  ownerAgentId?: string | null;
  onChanged: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [deliveryStep, setDeliveryStep] = useState<string>();
  const [audit, setAudit] = useState(false);
  const [workOpen, setWorkOpen] = useState(false);
  const { act, busy, error } = useExecutionAction(execution.id, onChanged);
  const active = [
    "queued",
    "waiting_dependencies",
    "running",
    "pause_requested",
    "paused",
  ].includes(execution.status);
  return (
    <div className="execution-card" data-testid="execution-card">
      {workOpen && conversationId && (
        <Modal title="工作检查与重分析" wide onClose={() => setWorkOpen(false)}>
          <WorkPanel
            conversationId={conversationId}
            ownerAgentId={ownerAgentId}
            onChanged={onChanged}
          />
        </Modal>
      )}
      <button
        className="execution-heading"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
      >
        {execution.finish_reason === "approval_required" ? (
          <span className="status">等待确认</span>
        ) : execution.status === "succeeded" &&
          execution.research_summary?.status === "incomplete" ? (
          <span className="status">联网核验未完成（历史执行）</span>
        ) : execution.status === "succeeded" ? (
          <span className="status status-succeeded">本轮执行结束</span>
        ) : (
          <Status value={execution.status} />
        )}
        <span>
          {execution.steps
            .filter((s) => !s.gate)
            .map((s) => s.name)
            .join(" · ")}
        </span>
        <small>
          {execution.research_summary?.status === "incomplete" &&
            "联网核验未完成 · "}
          步骤 {execution.progress.delivered}/{execution.progress.total}
          {execution.execution_policy &&
            ` · 已运行 ${durationLabel(execution.execution_policy.elapsed_seconds)}`}
        </small>
        <ChevronDown size={14} />
      </button>
      {execution.run_id && showNavigation && (
        <ExecutionNavigation runId={execution.run_id} />
      )}
      {expanded && conversationId && (
        <button
          className="button secondary small"
          onClick={() => setWorkOpen(true)}
        >
          工作检查与重分析
        </button>
      )}
      {(expanded || active || execution.can_retry) && (
        <ErrorBoundary
          scope="execution"
          resetKey={`${execution.id}:${execution.status}:${execution.used_calls}:${expanded}`}
          ids={{ runId: execution.run_id }}
        >
          {execution.superseded_by && (
            <p className="muted">历史安排 · 已有后续版本</p>
          )}
          <StepList steps={execution.steps} />
          <ContinueExecution execution={execution} onChanged={onChanged} />
          {execution.research_summary && (
            <details className="execution-policy-details">
              <summary>联网执行记录</summary>
              <p>
                {execution.research_summary.budget_mode === "auto"
                  ? "自动搜索"
                  : "自定义联网保护"}
                {" · "}搜索发送尝试{" "}
                {execution.research_summary.search_attempts ?? "未记录"} 次
                {" · "}网页读取尝试{" "}
                {execution.research_summary.read_attempts ?? "未记录"} 次
              </p>
              <p>
                请求成功{" "}
                {execution.research_summary.successful_requests ?? "未记录"} 次
                {" · "}请求失败{" "}
                {execution.research_summary.failed_requests ?? "未记录"} 次
                {" · "}结果未知{" "}
                {execution.research_summary.unknown_requests ?? "未记录"} 次
                {" · "}复用正文{" "}
                {execution.research_summary.cached_reads ?? "未记录"} 次{" · "}
                待执行 {execution.research_summary.pending_operations} 项
              </p>
              {execution.research_summary.historical_dispatch_unknown && (
                <p>历史未记录逐次发送，不能由工具次数推定实际请求数。</p>
              )}
              <p>
                {execution.research_summary.reported_credits === null
                  ? "服务未完整报告积分消耗，费用未知。"
                  : `服务报告消耗 ${execution.research_summary.reported_credits} 积分；不能据此推定金额。`}
                请求返回不等于内容已核实，搜索摘要与网页正文分别记录。
              </p>
            </details>
          )}
          {execution.execution_policy && (
            <details className="execution-policy-details">
              <summary>执行保护与用量</summary>
              <p>
                {execution.execution_policy.mode === "auto"
                  ? "自动执行"
                  : `模型请求次数上限 ${execution.execution_policy.call_limit}`}{" "}
                · 已请求 {execution.used_calls} 次 · 累计运行时限{" "}
                {durationLabel(execution.execution_policy.time_limit_seconds)}
              </p>
              {execution.execution_policy.cycle_call_limit !== null &&
                execution.execution_policy.cycle_call_limit !== undefined && (
                  <p>
                    本轮任务共享请求次数上限{" "}
                    {execution.execution_policy.cycle_call_limit}
                  </p>
                )}
              <p>
                每步骤连续 {execution.execution_policy.tool_rounds_per_step}{" "}
                轮工具交互、连续{" "}
                {execution.execution_policy.repeated_tool_turns}{" "}
                次相同工具及参数或连续三次可重试请求失败时暂停。费用未知，可在调用明细查看已报告用量。
              </p>
            </details>
          )}
          {expanded &&
            execution.steps.map((step) => (
              <div className="execution-step-detail" key={step.key}>
                <strong>{step.name}</strong>
                <StepRecovery
                  execution={execution}
                  step={step}
                  onChanged={onChanged}
                />
                <StepDiagnostics step={step} />
                {step.id && (
                  <button
                    className="delivery-open"
                    onClick={() => setDeliveryStep(step.id)}
                  >
                    正文与版本
                  </button>
                )}
              </div>
            ))}
          <CallBreakdown steps={execution.steps} />
          {execution.run_id && (
            <CapabilityOperations runId={execution.run_id} />
          )}
          {execution.steps.some(
            (s) => s.delivery_status === "missing" || s.stale_inputs?.length,
          ) && (
            <p className="notice">
              部分交付缺正文或引用了旧输入，请查看正文版本并复核。
            </p>
          )}
          <div className="execution-meta">
            <span>
              {execution.context_mode === "independent"
                ? "独立输入"
                : "讨论快照"}{" "}
              · {execution.history_count} 条历史 · {execution.reference_count}{" "}
              项引用{execution.wait_for.length ? " · 等待指定成果" : ""}
            </span>
            <div>
              {execution.status === "paused" &&
              !execution.can_continue &&
              (!taskStage || taskStage === "running") &&
              execution.finish_reason !== "approval_required" ? (
                <button disabled={busy} onClick={() => void act("resume")}>
                  恢复
                </button>
              ) : (
                ["queued", "running", "waiting_dependencies"].includes(
                  execution.status,
                ) && (
                  <button disabled={busy} onClick={() => void act("pause")}>
                    暂停
                  </button>
                )
              )}
              {active && (
                <button disabled={busy} onClick={() => void act("cancel")}>
                  取消
                </button>
              )}
              {execution.can_retry && (
                <button disabled={busy} onClick={() => void act("retry")}>
                  重试
                </button>
              )}
              {execution.can_research_recheck && (
                <button
                  disabled={busy}
                  title="创建新的执行，会重新发送模型与联网请求，可能产生费用；保留历史答复和固定资料范围。"
                  onClick={() => void act("research_recheck")}
                >
                  按新策略重新联网核验
                </button>
              )}
              {execution.run_id && (
                <button onClick={() => setAudit(true)}>输入与运行</button>
              )}
            </div>
          </div>
        </ErrorBoundary>
      )}
      <OperationsList operations={operations} onChanged={onChanged} />
      {execution.finish_reason === "approval_required" ? (
        <p className="notice">
          {taskStage && taskStage !== "running"
            ? "等待确认平台变更，处理后点击开始运行。"
            : "等待你确认平台变更，处理后继续。"}
        </p>
      ) : (
        <ErrorNote
          message={
            error || (execution.can_continue ? undefined : execution.error)
          }
        />
      )}
      {deliveryStep && (
        <DeliveryDialog
          stepId={deliveryStep}
          onClose={() => setDeliveryStep(undefined)}
          onChanged={onChanged}
        />
      )}
      {audit && execution.run_id && (
        <ContextModal
          runId={execution.run_id}
          onClose={() => setAudit(false)}
        />
      )}
    </div>
  );
}
