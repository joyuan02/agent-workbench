import { useState } from "react";
import { RotateCcw } from "lucide-react";
import { ErrorNote, Modal } from "../components/ui";
import type { Execution, PlanStep } from "./types";
import { useExecutionAction } from "./useExecutionAction";

export function StepRecovery({
  execution,
  step,
  onChanged,
}: {
  execution: Execution;
  step: PlanStep;
  onChanged: () => void;
}) {
  const [confirm, setConfirm] = useState(false);
  const { act, busy, error } = useExecutionAction(execution.id, onChanged);
  const retryable =
    execution.can_retry &&
    (step.status === "failed" ||
      (execution.finish_reason === "budget_exhausted" &&
        !["succeeded", "skipped"].includes(step.status ?? "")));
  if (!retryable && !execution.can_rerun) return null;
  return (
    <div className="step-recovery">
      {retryable && (
        <button disabled={busy} onClick={() => void act("retry", step.key)}>
          <RotateCcw size={12} />
          {busy ? "提交中…" : "重试此步"}
        </button>
      )}
      {execution.can_rerun && (
        <button disabled={busy} onClick={() => setConfirm(true)}>
          从此步重跑
        </button>
      )}
      <ErrorNote message={error} />
      {confirm && (
        <Modal title="从此步重跑" onClose={() => setConfirm(false)}>
          <p>
            重新执行「{step.name}
            」及依赖它的后续步骤。原结果和尝试记录保留；其他分支沿用已交付成果。调用消耗继续计入本轮额度。
          </p>
          <p className="muted">
            如果本步骤已执行平台写操作，需新建一轮任务并明确安排，避免重复修改。
          </p>
          <ErrorNote message={error} />
          <div className="modal-actions">
            <button
              className="button secondary"
              onClick={() => setConfirm(false)}
            >
              取消
            </button>
            <button
              className="button primary"
              disabled={busy}
              onClick={async () => {
                if (await act("rerun", step.key)) setConfirm(false);
              }}
            >
              确认重跑
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
