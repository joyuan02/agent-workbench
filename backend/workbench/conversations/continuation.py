"""An explicit, idempotent continuation extends only the exhausted resource."""

from copy import deepcopy

from sqlalchemy import select

from workbench.capabilities.models import CapabilityOperation
from workbench.common import fingerprint
from workbench.conversations.models import TaskCycle
from workbench.errors import Conflict, DomainError
from workbench.runtime.execution_policy import automatic, protected
from workbench.runtime.models import RunStep, StepAttempt, WorkflowRun
from workbench.runtime.service import emit


def continue_protected(session, item, execution, run):
    if run.status in ("queued", "running"):
        return execution
    if run.status != "paused" or not protected(run):
        raise Conflict("当前执行未因运行保护暂停，请使用对应的恢复或重试操作")
    if session.scalar(
        select(CapabilityOperation.id)
        .where(
            CapabilityOperation.issue_run_id == run.id,
            CapabilityOperation.status.in_(("running", "unknown")),
        )
        .limit(1)
    ):
        raise Conflict("有外部操作尚未确认结果，请先核对远端回执后继续")
    steps = list(session.scalars(select(RunStep).where(RunStep.issue_run_id == run.id)))
    from workbench.resources.models import WebRequestAttempt

    if session.scalar(
        select(WebRequestAttempt.id)
        .where(
            WebRequestAttempt.issue_run_id == run.id,
            WebRequestAttempt.state.in_(("reserved", "sending", "unknown")),
        )
        .limit(1)
    ):
        raise DomainError(
            "web_request_unknown",
            "联网请求结果未知，不能自动重发；请核对记录，取消原执行后可按新策略重新联网核验。",
            409,
        )
    from workbench.runtime.execution_policy import PROTECTION_REASONS

    for step in steps:
        if step.status != "failed":
            continue
        last = session.scalar(
            select(StepAttempt)
            .where(StepAttempt.step_id == step.id)
            .order_by(StepAttempt.number.desc())
            .limit(1)
        )
        retry_safe = (
            last and (last.tool_response or {}).get("failure", {}).get("retry_safe") is True
        )
        if (
            last
            and (last.tool_response or {}).get("code") not in PROTECTION_REASONS
            and not (run.finish_reason == "repeated_provider_failures" and retry_safe)
        ):
            raise Conflict("另有技术失败的步骤，请先重试失败节点")
    reason = run.finish_reason
    manifest = deepcopy(run.manifest)
    config, limits = manifest["config"], manifest.setdefault("execution_limits", {})
    before = {
        "max_calls": config["max_calls"],
        "time_limit_seconds": limits.get("total_timeout_seconds", 3600),
    }
    cycle = session.get(TaskCycle, manifest.get("cycle_id")) if manifest.get("cycle_id") else None
    from workbench.resources.web_accounting import WEB_PROTECTIONS, continue_web

    if reason in WEB_PROTECTIONS:
        continue_web(session, run, limits, reason)
    if reason == "capability_protection":
        from workbench.policies import MAX_CAPABILITY_CALLS_PER_TASK

        limits["capability_extension"] = (
            limits.get("capability_extension", 0) + MAX_CAPABILITY_CALLS_PER_TASK
        )
    if reason == "budget_exhausted":
        # A click grants another configured slice. Used counters are never reset.
        if not automatic(config) and run.used_calls >= config["max_calls"]:
            config["max_calls"] = run.used_calls + config.get(
                "call_slice_calls", config["max_calls"]
            )
        if cycle and cycle.execution_mode != "auto" and cycle.used_calls >= cycle.max_calls:
            cycle.max_calls = cycle.used_calls + config.get("cycle_slice_calls", cycle.max_calls)
        workflow = session.get(WorkflowRun, run.workflow_run_id)
        workflow.max_calls = max(workflow.max_calls, config["max_calls"], workflow.used_calls + 1)
    elif reason == "task_time_budget":
        duration = limits.get("time_slice_seconds", limits.get("total_timeout_seconds", 3600))
        limits["total_timeout_seconds"] = (
            max(limits.get("total_timeout_seconds", 3600), run.active_elapsed_seconds) + duration
        )
    elif reason in ("tool_round_limit", "repeated_tool_calls"):
        bases = limits.setdefault("tool_turn_bases", {})
        for step in steps:
            if step.status in ("succeeded", "skipped"):
                continue
            turns = list(
                session.scalars(
                    select(StepAttempt).where(
                        StepAttempt.step_id == step.id, StepAttempt.status == "tool_calls"
                    )
                )
            )
            # Last turn has not been applied at this boundary; keep it in the new slice.
            bases[step.id] = max(0, len(turns) - 1)
    manifest["manifest_hash"] = fingerprint(
        {k: v for k, v in manifest.items() if k != "manifest_hash"}
    )
    run.manifest = manifest
    execution.plan = {
        **execution.plan,
        "max_calls": config["max_calls"],
        "execution_limits": deepcopy(limits),
    }
    for step in steps:
        if step.status not in ("succeeded", "skipped"):
            step.status = "pending"
    from workbench.conversations.recovery import start_for_recovery

    start_for_recovery(session, item, execution)
    run.status, run.error, run.finish_reason, run.finished_at = "queued", None, None, None
    run.lease_owner, run.lease_expires_at, run.last_active_at = None, None, None
    execution.status, execution.error = "queued", None
    workflow = session.get(WorkflowRun, run.workflow_run_id)
    workflow.status, workflow.finished_at = "running", None
    emit(
        session,
        workflow.id,
        run.id,
        "execution_continued",
        reason=reason,
        preserved_calls=run.used_calls,
        preserved_elapsed_seconds=run.active_elapsed_seconds,
        before=before,
        after={
            "max_calls": config["max_calls"],
            "time_limit_seconds": limits.get("total_timeout_seconds", 3600),
        },
    )
    return execution
