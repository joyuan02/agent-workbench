import type { PlanStep } from "./types";
import { parseDiagnostics, parseUsage, summarizeUsage } from "./usage";
export function CallBreakdown({ steps }: { steps: PlanStep[] }) {
  const attempts = steps.flatMap((s) => s.attempts ?? []);
  if (!attempts.length) return null;
  const totals = summarizeUsage(
    attempts.map((attempt) => parseUsage(attempt.usage)),
  );
  const groups: Record<string, number> = {
    完整响应: 0,
    工具轮次: 0,
    连接或服务失败: 0,
    输出截断: 0,
    缺正文或缺项: 0,
    其他或进行中: 0,
  };
  for (const a of attempts) {
    const code = parseDiagnostics(a.diagnostics).errorCode;
    const label =
      a.status === "succeeded"
        ? "完整响应"
        : a.status === "tool_calls"
          ? "工具轮次"
          : code === "provider_output_limit"
            ? "输出截断"
            : code.startsWith("delivery_")
              ? "缺正文或缺项"
              : [
                    "provider_connection",
                    "provider_timeout",
                    "provider_error",
                  ].includes(code)
                ? "连接或服务失败"
                : "其他或进行中";
    groups[label]++;
  }
  return (
    <details className="call-breakdown">
      <summary>调用明细</summary>
      <div>
        {Object.entries(groups)
          .filter(([, n]) => n)
          .map(([k, n]) => (
            <span key={k}>
              {k} {n}
            </span>
          ))}
        <small>
          {(
            [
              ["input_tokens", "输入"],
              ["output_tokens", "生成"],
            ] as const
          ).map(([key, label]) => {
            const total = totals[key];
            return (
              <span key={key}>
                {label}：{total.sum ?? "未知"}
                {total.overflow ? "（超出可精确汇总范围）" : ""}
                {total.knownCalls > 0 && total.unknownCalls > 0
                  ? "（部分已报告）"
                  : ""}{" "}
                · 未报告 {total.unknownCalls} 次{" "}
              </span>
            );
          })}
          · 记忆整理额外调用 0 次（原文索引）
        </small>
        {attempts.map((attempt, index) => {
          const diagnostics = parseDiagnostics(attempt.diagnostics);
          return (
            <small key={index}>
              调用 {index + 1} · 首响应{" "}
              {diagnostics.firstDataSeconds !== null
                ? diagnostics.firstDataSeconds + "秒"
                : "未记录"}{" "}
              · 首段正文{" "}
              {diagnostics.firstContentSeconds !== null
                ? diagnostics.firstContentSeconds + "秒"
                : "未记录"}{" "}
              · 总耗时{" "}
              {diagnostics.elapsedSeconds !== null
                ? diagnostics.elapsedSeconds + "秒"
                : "未记录"}
            </small>
          );
        })}
        <small>
          每次模型请求均记录用量；自定义次数限制按请求计数。费用未知，网络失败的远端计费状态也可能未知。
        </small>
      </div>
    </details>
  );
}
