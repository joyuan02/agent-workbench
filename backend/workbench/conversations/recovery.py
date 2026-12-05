"""Recover failed nodes in place; replay creates a versioned descendant branch."""

from copy import deepcopy

from sqlalchemy import select

from workbench.capabilities.authorization import frozen_authority
from workbench.common import fingerprint, new_id
from workbench.conversations.inputs import actor_snapshot
from workbench.conversations.models import (
    ConversationExecution,
    ConversationMember,
    ExecutionCommand,
    Message,
    TaskCycle,
)
from workbench.conversations.schemas import RunSettings
from workbench.conversations.task_plan import execution_run, recoverable_in_current_round
from workbench.errors import Conflict, DomainError
from workbench.issues.service import lock_graph
from workbench.runtime.models import (
    ACTIVE_STATUSES,
    AgentRun,
    Artifact,
    IssueRun,
    RunStep,
    StepAttempt,
    WorkflowRun,
)
from workbench.runtime.service import apply_action, emit


def remaining_calls(session, item, execution, run):
    cycle = session.get(TaskCycle, item.active_cycle_id) if item.active_cycle_id else None
    from workbench.runtime.execution_policy import automatic

    limits = (
        []
        if automatic(execution.plan)
        else [execution.plan.get("max_calls", 12) - (run.used_calls if run else 0)]
    )
    if cycle and cycle.execution_mode != "auto":
        limits.append(cycle.max_calls - cycle.used_calls)
    return min(limits) if limits else None


def refresh_retry_actors(session, execution, run, steps, settings):
    slots = {s.slot for s in steps}
    snapshots = {}
    for actor in session.scalars(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot.in_(slots))
    ):
        member = session.get(ConversationMember, actor.slot)
        if not member or not member.active:
            raise Conflict("失败节点的成员已移除，请恢复成员或开始新一轮")
        fresh = actor_snapshot(
            session, member, settings, execution.id, actor.snapshot.get("execution_layers")
        )
        from workbench.runtime.compatibility import validate_retry

        validate_retry(actor.snapshot, fresh)
        # Retrying cannot widen the authority of an already authorized task.
        fresh["permissions"] = actor.snapshot["permissions"]
        fresh["capability_authorization"] = deepcopy(frozen_authority(actor.snapshot))
        old_protocol = (
            (actor.snapshot.get("channel") or {})
            .get("config", {})
            .get("protocol", "chat_completions")
        )
        new_protocol = (
            (fresh.get("channel") or {}).get("config", {}).get("protocol", "chat_completions")
        )
        tool_steps = [s.id for s in steps if s.slot == actor.slot]
        has_tools = session.scalar(
            select(StepAttempt.id)
            .where(StepAttempt.step_id.in_(tool_steps), StepAttempt.status == "tool_calls")
            .limit(1)
        )
        if has_tools and old_protocol != new_protocol:
            raise Conflict("本节点已保存工具交互，切换协议后无法安全续接；请使用同一协议重试")
        actor.snapshot, actor.agent_version_id = fresh, fresh["agent_version_id"]
        snapshots[actor.slot] = fresh
    manifest = deepcopy(run.manifest)
    manifest["participants"] = [snapshots.get(p["member_id"], p) for p in manifest["participants"]]
    manifest["manifest_hash"] = fingerprint(
        {k: v for k, v in manifest.items() if k != "manifest_hash"}
    )
    run.manifest = manifest
    execution.plan = {**execution.plan, "participants": manifest["participants"]}


def start_for_recovery(session, item, execution):
    from workbench.memory.service import touch

    touch(session, item)
    if item.archived:
        raise Conflict("请先恢复已归档的任务")
    if item.kind == "workspace" and item.stage != "running":
        from workbench.conversations.stages import record_transition

        record_transition(
            session, item, item.stage, "running", "recovery:" + new_id(), "", [execution.id]
        )


def sync_budget(session, item, execution, run):
    from workbench.runtime.execution_policy import automatic

    options = RunSettings.model_validate(item.run_settings)
    configured = options.max_calls
    cycle = session.get(TaskCycle, item.active_cycle_id) if item.active_cycle_id else None
    if cycle and cycle.execution_mode != "auto" and configured > cycle.max_calls:
        cycle.max_calls = configured
    if not automatic(run.manifest["config"]) and configured > execution.plan.get("max_calls", 12):
        execution.plan = {**execution.plan, "max_calls": configured}
        manifest = deepcopy(run.manifest)
        manifest["config"]["max_calls"] = configured
        manifest["manifest_hash"] = fingerprint(
            {k: v for k, v in manifest.items() if k != "manifest_hash"}
        )
        run.manifest = manifest
        workflow = session.get(WorkflowRun, run.workflow_run_id)
        workflow.max_calls = max(configured, workflow.used_calls)


def retry_execution(
    session, item, execution, settings, step_key=None, member_ids=None, *, frozen=False
):
    frozen = frozen or bool(execution.inputs.get("independent_review"))
    run = execution_run(session, execution)
    if run:
        other = session.scalar(
            select(IssueRun.id)
            .where(
                IssueRun.conversation_id == item.id,
                IssueRun.id != run.id,
                IssueRun.status.in_(ACTIVE_STATUSES),
            )
            .limit(1)
        )
        if other:
            raise Conflict("任务中还有其他运行或暂停的执行，请先处理当前执行")
        if not frozen:
            sync_budget(session, item, execution, run)
    if not run:
        if execution.status != "failed":
            raise Conflict("当前执行没有可重试的失败节点")
        start_for_recovery(session, item, execution)
        execution.status, execution.error = "queued", None
        return execution
    if run.status in ("queued", "running"):
        return execution  # Concurrent retry buttons converge on this same durable run.
    from workbench.runtime.execution_policy import protected

    budget_pause = (
        run.status == "paused" and protected(run) and run.finish_reason == "budget_exhausted"
    )
    if budget_pause:
        left = remaining_calls(session, item, execution, run)
        if left is not None and left <= 0:
            raise DomainError(
                "budget_exhausted", "已达到模型请求限制，可点击继续执行或调整自定义限制"
            )
    if run.status not in ("failed", "partial") and not budget_pause:
        raise Conflict("仅失败或额度耗尽的执行可以重试")
    steps = list(session.scalars(select(RunStep).where(RunStep.issue_run_id == run.id)))
    failed = [s for s in steps if s.status == "failed"]
    if not failed:
        unfinished = [s for s in steps if s.status not in ("succeeded", "skipped")]
        if unfinished:
            boundary = min(s.ordinal for s in unfinished)
            failed = [s for s in unfinished if s.ordinal == boundary]
    if step_key:
        if not any(s.key == step_key for s in failed):
            raise Conflict("该节点没有失败，请使用从此步重跑")
        # Other failed parallel branches remain blocked until explicitly retried.
        failed = [s for s in failed if s.key == step_key]
    if member_ids:
        failed = [s for s in failed if s.slot in member_ids]
    if not failed:
        # A protocol/handoff failure can occur after the final output was saved.
        if any(s.status not in ("succeeded", "skipped") for s in steps):
            raise Conflict("未找到匹配的失败节点，请在运行记录中选择节点")
    remaining = remaining_calls(session, item, execution, run)
    if remaining is not None and remaining <= 0:
        raise DomainError(
            "budget_exhausted", "调用额度已耗尽；请调整任务调用上限后重试，消耗记录会保留"
        )
    if not frozen:
        refresh_retry_actors(session, execution, run, failed, settings)
    for step in failed:
        for attempt in session.scalars(
            select(StepAttempt).where(
                StepAttempt.step_id == step.id, StepAttempt.status == "started"
            )
        ):
            from workbench.common import now

            attempt.status, attempt.finished_at = "unknown", now()
            attempt.error = "上次执行未确认提交，远端调用结果未知，消耗已保留"
        step.status = "pending"
        step.delivery_repairs = 0
    start_for_recovery(session, item, execution)
    run.status, run.error, run.finish_reason, run.finished_at = "queued", None, None, None
    run.lease_owner, run.lease_expires_at = None, None
    workflow = session.get(WorkflowRun, run.workflow_run_id)
    workflow.status, workflow.finished_at = "running", None
    execution.status, execution.error = "queued", None
    emit(
        session,
        run.workflow_run_id,
        run.id,
        "retry_requested",
        steps=[s.key for s in failed],
        configuration="frozen" if frozen else "current",
        preserved_calls=run.used_calls,
    )
    return execution


def rerun_from(
    session, item, execution, step_key, settings, store, *, transform=None, rerun_all=False
):
    if execution.inputs.get("independent_review"):
        raise Conflict("请从原成果发起新的独立复核，以便重新确认资料和复核者版本")
    run = execution_run(session, execution)
    if not run or run.status in ACTIVE_STATUSES:
        raise Conflict("请先结束或取消当前执行，再从节点重跑")
    sync_budget(session, item, execution, run)
    definitions = execution.plan["steps"]
    if step_key not in {s["key"] for s in definitions}:
        raise Conflict("请选择要重新执行的节点")
    affected = {s["key"] for s in definitions} if rerun_all else {step_key}
    while True:
        children = {
            s["key"]
            for s in definitions
            if (set(s["input_step_keys"]) | set(s.get("depends_on", []))) & affected
        }
        if children <= affected:
            break
        affected |= children
    from workbench.permissions.models import ToolOperation

    affected_ids = list(
        session.scalars(
            select(RunStep.id).where(RunStep.issue_run_id == run.id, RunStep.key.in_(affected))
        )
    )
    from workbench.capabilities.models import CapabilityOperation

    effects = list(
        session.scalars(
            select(CapabilityOperation).where(CapabilityOperation.step_id.in_(affected_ids))
        )
    )
    if any(
        o.status in ("running", "unknown")
        or (o.status == "applied" and o.snapshot.get("effect") != "pure")
        for o in effects
    ):
        raise Conflict("该分支包含已生效或结果未知的外部操作，请先核对，再创建明确的新一轮")
    if session.scalar(
        select(ToolOperation.id)
        .where(
            ToolOperation.step_id.in_(affected_ids),
            ToolOperation.tool_name == "workbench_change_agents",
            ToolOperation.status == "applied",
        )
        .limit(1)
    ):
        raise Conflict("该分支已完成平台写操作。请创建新一轮并明确新的变更目标，避免重跑时重复修改")
    old_artifacts = {
        s.key: a
        for s, a in session.execute(
            select(RunStep, Artifact)
            .join(Artifact, Artifact.producer_step_id == RunStep.id)
            .where(RunStep.issue_run_id == run.id, Artifact.is_current.is_(True))
        )
    }
    needed = {
        k
        for s in definitions
        if s["key"] in affected
        for k in s["input_step_keys"]
        if k not in affected
    }
    if not needed <= old_artifacts.keys():
        raise Conflict("上游成果尚未交付，无法从此节点重跑")
    remaining = remaining_calls(session, item, execution, run)
    if remaining is not None and remaining < len(affected):
        raise DomainError(
            "budget_exhausted", "剩余额度不足以重跑该节点和后续步骤，请调整任务调用上限"
        )
    eid = new_id()
    message = Message(
        conversation_id=item.id,
        role="user",
        author_name="我",
        content="从节点重新运行：" + next(s["name"] for s in definitions if s["key"] == step_key),
        references=[],
    )
    session.add(message)
    session.flush()
    inputs = deepcopy(execution.inputs)
    inputs["wait_for"] = []

    plan = deepcopy(execution.plan)
    plan["goal"] = (
        execution.plan.get("goal") or session.get(Message, execution.source_message_id).content
    )
    plan.pop("superseded_by", None)
    original_steps = list(session.scalars(select(RunStep).where(RunStep.issue_run_id == run.id)))
    plan["reuse_steps"] = {
        s.key: {
            "status": s.status,
            "artifact_id": old_artifacts[s.key].id if s.key in old_artifacts else None,
        }
        for s in original_steps
        if s.key not in affected
    }
    plan.update(
        replaces_execution_id=execution.id,
        rerun_from=step_key,
        invalidated_step_keys=[],
        replaced_step_keys=sorted(affected),
        scope="task",
        cycle_id=item.active_cycle_id,
    )
    for participant in plan["participants"]:
        member = session.get(ConversationMember, participant["member_id"])
        fresh = actor_snapshot(session, member, settings, eid, participant.get("execution_layers"))
        fresh["permissions"] = participant["permissions"]
        fresh["capability_authorization"] = deepcopy(frozen_authority(participant))
        participant.update(fresh)
    if transform is not None:
        inputs, plan = transform(inputs, plan)
    result = ConversationExecution(
        id=eid,
        conversation_id=item.id,
        source_message_id=message.id,
        plan=plan,
        inputs=inputs,
        status="queued",
        request_key="rerun:" + eid,
        request_hash=fingerprint(plan),
    )
    session.add(result)
    session.flush()
    execution.plan = {
        **execution.plan,
        "superseded_by": eid,
        "invalidated_step_keys": sorted(affected),
    }
    item.active_task_execution_id = eid
    start_for_recovery(session, item, result)
    return result


def execute_action(session, item, execution, data, key, settings, store):
    lock_graph(session)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    digest = fingerprint(data.model_dump())
    previous = session.scalar(
        select(ExecutionCommand).where(
            ExecutionCommand.execution_id == execution.id, ExecutionCommand.request_key == key
        )
    )
    if previous:
        if previous.request_hash != digest:
            raise Conflict("同一请求标识不能用于不同操作")
        return session.get(ConversationExecution, previous.result_execution_id)
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, item.id)
    if not recoverable_in_current_round(item, execution) and data.action in (
        "retry",
        "rerun",
        "resume",
        "continue",
    ):
        raise Conflict("这是历史轮次的执行，请在新一轮中引用所需成果")
    if execution.plan.get("superseded_by") and data.action in (
        "retry",
        "rerun",
        "resume",
        "continue",
    ):
        raise Conflict("该安排已有后续版本，请操作当前版本")
    if data.action in ("retry", "rerun", "resume", "continue", "research_recheck"):
        from workbench.memory.service import touch
        from workbench.runtime.protocol import require_compatible_workers

        require_compatible_workers(session)

        touch(session, item)
    if data.action == "research_recheck":
        from workbench.conversations.research_recheck import recheck

        result = recheck(session, item, execution, settings)
    elif data.action == "continue":
        from workbench.conversations.continuation import continue_protected

        run = execution_run(session, execution)
        if not run:
            raise Conflict("当前执行没有可继续的运行记录")
        result = continue_protected(session, item, execution, run)
    elif data.action == "retry":
        result = retry_execution(session, item, execution, settings, data.step_key)
    elif data.action == "rerun":
        result = rerun_from(session, item, execution, data.step_key, settings, store)
    else:
        run = execution_run(session, execution)
        if item.kind == "workspace" and item.stage != "running" and data.action == "resume":
            raise Conflict("请先将任务移到运行中，或点击开始运行")
        if run:
            from workbench.runtime.execution_policy import protected

            if data.action == "resume" and protected(run):
                from workbench.conversations.continuation import continue_protected

                continue_protected(session, item, execution, run)
            else:
                apply_action(session, run.id, data.action)
            execution.status = run.status
        else:
            targets = {
                ("draft", "cancel"): "cancelled",
                ("queued", "pause"): "paused",
                ("paused", "resume"): "queued",
                ("queued", "cancel"): "cancelled",
                ("paused", "cancel"): "cancelled",
            }
            target = targets.get((execution.status, data.action))
            if not target:
                raise Conflict("当前状态不能执行此操作")
            execution.status, execution.error = target, None
        result = execution
    session.add(
        ExecutionCommand(
            execution_id=execution.id,
            request_key=key,
            request_hash=digest,
            result_execution_id=result.id,
        )
    )
    return result
