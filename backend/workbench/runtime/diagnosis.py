"""Evidence-based failure candidates; no fabricated causal certainty or automatic reruns."""

from sqlalchemy import select

from workbench.framework.graph import dependencies
from workbench.runtime.failures import attempt_failure
from workbench.runtime.models import RunStep, StepAttempt


def diagnose(session, run):
    steps = list(session.scalars(select(RunStep).where(RunStep.issue_run_id == run.id)))
    by_key = {s.key: s for s in steps}
    observations = []
    for step in steps:
        attempts = list(
            session.scalars(
                select(StepAttempt)
                .where(StepAttempt.step_id == step.id)
                .order_by(StepAttempt.number)
            )
        )
        failed = [a for a in attempts if a.status in ("failed", "unknown", "interrupted")]
        blockers = [
            k
            for k in dependencies(run, step, steps)
            if by_key[k].status not in ("succeeded", "skipped")
        ]
        if not failed and step.status != "failed" and not blockers:
            continue
        observations.append(
            {
                "step_id": step.id,
                "step_key": step.key,
                "status": step.status,
                "blocked_by": blockers,
                "attempts": [
                    {
                        "id": a.id,
                        "number": a.number,
                        "status": a.status,
                        "error": a.error,
                        "code": attempt_failure(a)["code"],
                        "failure": attempt_failure(a),
                        "diagnostics": a.tool_response.get("diagnostics", {}),
                    }
                    for a in failed
                ],
                "interpretation": "有上游依赖尚未交付"
                if blockers
                else "此步骤存在执行失败或结果未知记录",
            }
        )
    return {
        "run_id": run.id,
        "status": run.status,
        "finish_reason": run.finish_reason,
        "error": run.error,
        "observations": observations,
        "scope": "基于已记录状态和依赖定位检查点，不证明唯一根因，不自动扩大权限或重跑。",
    }
