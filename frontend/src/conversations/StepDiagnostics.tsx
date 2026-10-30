import { useState } from "react";
import { Check, Copy } from "lucide-react";
import type { PlanStep } from "./types";
import { Markdown } from "../components/ui";
import { parseDiagnostics, parseUsage } from "./usage";

export function StepDiagnostics({ step }: { step: PlanStep }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      const text = JSON.stringify(
        {
          step: step.key,
          attempts: step.attempts?.map(
            ({ partial_response: _partial, ...attempt }) => attempt,
          ),
        },
        null,
        2,
      );
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  if (!step.attempts?.length) return null;
  return (
    <details className="step-diagnostics">
      <summary>尝试记录 · {step.attempts.length}</summary>
      <button className="diagnostics-copy" onClick={() => void copy()}>
        {copied ? <Check size={12} /> : <Copy size={12} />}
        {copied ? "已复制" : "复制诊断"}
      </button>
      {step.attempts.map((attempt) => {
        const diagnostics = parseDiagnostics(attempt.diagnostics);
        const usage = parseUsage(attempt.usage);
        return (
          <div className="attempt-record" key={attempt.number}>
            <strong>
              第 {attempt.number} 次 ·{" "}
              {attempt.status === "succeeded"
                ? "交付"
                : attempt.status === "tool_calls"
                  ? "工具交互"
                  : attempt.status === "failed"
                    ? "失败"
                    : attempt.status === "unknown"
                      ? "结果未知"
                      : "运行中"}
            </strong>
            {typeof attempt.error === "string" && attempt.error && (
              <p className="attempt-error">{attempt.error}</p>
            )}
            <dl>
              {diagnostics.details.map(({ path, text }) => (
                <div key={"diagnostics." + path}>
                  <dt>{path}</dt>
                  <dd>{text}</dd>
                </div>
              ))}
              {usage.details.map(({ path, text }) => (
                <div key={"usage." + path}>
                  <dt>{path}</dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
            {typeof attempt.partial_response === "string" &&
              attempt.partial_response && (
                <details className="unfinished-response">
                  <summary>未完成片段 · 未交付给后继</summary>
                  <Markdown content={attempt.partial_response} />
                </details>
              )}
          </div>
        );
      })}
    </details>
  );
}
