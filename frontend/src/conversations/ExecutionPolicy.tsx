import type { Execution } from "./types";
import { useExecutionAction } from "./useExecutionAction";
import { ErrorNote } from "../components/ui";

export type PolicySettings = {
  execution_mode?: "auto" | "custom";
  max_calls?: number;
};

export function executionMode(value: PolicySettings): "auto" | "custom" {
  return (
    value.execution_mode ?? (value.max_calls === undefined ? "auto" : "custom")
  );
}

export function ExecutionPolicyEditor({
  value,
  onChange,
}: {
  value: PolicySettings;
  onChange: (value: Required<PolicySettings>) => void;
}) {
  const mode = executionMode(value);
  return (
    <div className="execution-policy-editor">
      <label>
        执行方式
        <select
          aria-label="执行方式"
          value={mode}
          onChange={(e) =>
            onChange({
              execution_mode: e.target.value as "auto" | "custom",
              max_calls: value.max_calls ?? 12,
            })
          }
        >
          <option value="auto">自动执行</option>
          <option value="custom">自定义限制</option>
        </select>
      </label>
      {mode === "custom" && (
        <label>
          模型请求次数上限
          <input
            aria-label="模型请求次数上限"
            type="number"
            min={1}
            max={60}
            value={value.max_calls ?? 12}
            onChange={(e) =>
              onChange({
                execution_mode: mode,
                max_calls: Number(e.target.value),
              })
            }
          />
        </label>
      )}
      <small className="muted">
        自动执行按安排推进并保留成果，工作区完成后进入人工审查。达到运行时限、重复操作或连续失败保护时保存进度并暂停。模式应用于新提交的执行。
      </small>
    </div>
  );
}

export function durationLabel(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  return total < 60
    ? `${total} 秒`
    : `${Math.floor(total / 60)} 分 ${total % 60} 秒`;
}

export function continuationMessage(execution: Execution): string {
  const next = execution.continuation;
  if (!next) return "";
  if (next.reason === "web_request_unknown")
    return "上次联网请求结果未知，不能确认是否计费，不会自动重发。请核对记录；需要重新查询时先取消，再按新策略重新联网核验。";
  if (
    next.reason === "web_account_limit" ||
    next.reason === "web_authentication"
  )
    return "请先检查 Tavily 账号或连接。继续会再次尝试请求；若修改了连接，请取消原执行后按新策略重新联网核验。历史结果保留。";
  if (next.reason === "web_rate_limited")
    return "服务暂时限流，请等待后继续；继续会遵守服务返回的等待时间，已成功请求不会重发。";
  if (
    next.reason === "web_search_protection" ||
    next.reason === "web_read_protection"
  )
    return "已达到你设置的联网保护。继续将增加一段相同的自定义请求名额，只执行剩余请求，累计记录保留，可能产生服务费用。";
  if (next.reason === "web_verification_incomplete")
    return "联网核验未完成，草稿已保留。检查联网记录后可继续补充证据，不能将草稿当作已核实的结论。";
  if (next.additional_calls)
    return `已保存进度。继续将为本次执行增加 ${next.additional_calls} 次模型请求额度${next.additional_task_calls ? `，本轮共享额度增加 ${next.additional_task_calls} 次` : ""}，累计用量保留。`;
  if (next.additional_task_calls)
    return `已保存进度。继续将为本轮共享额度增加 ${next.additional_task_calls} 次模型请求，累计用量保留。`;
  if (next.additional_seconds)
    return `已保存进度。继续将增加 ${durationLabel(next.additional_seconds)}运行时间，累计耗时保留。`;
  return "已保存进度。查看操作记录后可继续，已完成的步骤和操作回执保留。";
}

export function ContinueExecution({
  execution,
  onChanged,
  compact = false,
}: {
  execution: Execution;
  onChanged: () => void;
  compact?: boolean;
}) {
  const { act, busy, error } = useExecutionAction(execution.id, onChanged);
  const blocked = execution.continuation?.blocked_reason;
  const waiting = (execution.continuation?.retry_after_seconds ?? 0) > 0;
  if (!execution.can_continue) return null;
  if (compact)
    return (
      <>
        <button
          className="button primary"
          disabled={busy || !!blocked || waiting}
          title={blocked || continuationMessage(execution)}
          onClick={() => void act("continue")}
        >
          {busy ? "提交中…" : "继续执行"}
        </button>
        <ErrorNote message={error} />
      </>
    );
  return (
    <div className="execution-continuation">
      <p>{execution.error || "运行保护已暂停此任务"}</p>
      <small>
        {blocked || continuationMessage(execution)}
        {waiting
          ? ` 剩余等待约 ${execution.continuation?.retry_after_seconds} 秒。`
          : ""}
      </small>
      <button
        className="button primary"
        disabled={busy || !!blocked || waiting}
        onClick={() => void act("continue")}
      >
        {busy ? "提交中…" : "继续执行"}
      </button>
      <ErrorNote message={error} />
    </div>
  );
}
