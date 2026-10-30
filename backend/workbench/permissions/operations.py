"""Durable, idempotent tool operations and approvals bound to exact change plans."""

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from workbench.common import fingerprint, now
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.service import lock_graph
from workbench.permissions.changes import apply_plan, compile_changes, recheck_plan
from workbench.permissions.models import ToolOperation
from workbench.permissions.policy import (
    actor_for,
    check_context,
    configs,
    snapshot_policy,
    write_audit,
)
from workbench.permissions.reads import execute_read
from workbench.permissions.tools import REGISTRY
from workbench.runtime.models import IssueRun, RunStep, StepAttempt


class ApprovalRequired(Exception):
    pass


def failure(error: DomainError) -> dict:
    return {
        "status": "denied" if error.status == 403 else "failed",
        "code": error.code,
        "message": error.message,
    }


def operation_digest(operation: ToolOperation) -> str:
    return fingerprint(
        {
            "agent_id": operation.agent_id,
            "run_id": operation.issue_run_id,
            "tool": operation.tool_name,
            "arguments": operation.arguments,
            "plan": operation.plan,
            "policy": operation.policy_snapshot,
        }
    )


def quotas(session, actor, units, *, exclude_id=None):
    policies = configs(session, actor)
    for config in policies:
        check_context(config, actor)
    where = [ToolOperation.issue_run_id == actor.run_id]
    if exclude_id:
        where.append(ToolOperation.id != exclude_id)
    calls = session.scalar(select(func.count()).select_from(ToolOperation).where(*where))
    changes = session.scalar(
        select(func.coalesce(func.sum(ToolOperation.unit_count), 0)).where(
            *where, ToolOperation.status.in_(["pending", "applied"])
        )
    )
    if calls >= min(c["max_tool_calls_per_task"] for c in policies):
        raise DomainError("tool_budget", "本次任务的平台工具次数已达上限", 403)
    if changes + units > min(c["max_changes_per_task"] for c in policies):
        raise DomainError("change_budget", "本次任务的角色变更数量已达上限", 403)


def perform_call(
    session: Session, run: IssueRun, step: RunStep, attempt: StepAttempt, call: dict
) -> ToolOperation:
    lock_graph(session)
    actor = actor_for(session, run, step)
    previous = session.scalar(
        select(ToolOperation).where(
            ToolOperation.attempt_id == attempt.id, ToolOperation.call_id == call["id"]
        )
    )
    if previous:
        if previous.tool_name != call["name"] or previous.arguments != call["arguments"]:
            raise Conflict("工具调用标识与参数不一致")
        return previous
    operation = ToolOperation(
        attempt_id=attempt.id,
        issue_run_id=run.id,
        step_id=step.id,
        agent_id=actor.agent_id,
        conversation_id=run.conversation_id,
        call_id=call["id"],
        tool_name=call["name"],
        arguments=call["arguments"],
        plan={},
        digest="",
        policy_snapshot={"frozen": actor.policy, "live": snapshot_policy(session, actor.agent_id)},
        status="denied",
        result={},
        expires_at=now() + 86400,
        unit_count=0,
    )
    try:
        quotas(session, actor, 0)
        if step.phase == "gate":
            raise DomainError("gate_readonly", "条件判断步骤不能执行平台管理工具", 403)
        if run.status != "running":
            raise DomainError("run_stopped", "任务已停止，工具操作未执行", 403)
        from workbench.conversations.delegation import TOOL_NAME, DelegateArgs

        definition = (
            (DelegateArgs, None, "任务交接")
            if call["name"] == TOOL_NAME
            else REGISTRY.get(call["name"])
        )
        if definition is None:
            raise DomainError("unknown_tool", "没有此平台工具", 403)
        schema = definition[0]
        arguments = schema.model_validate(call["arguments"])
        if call["name"] == TOOL_NAME:
            from workbench.conversations.delegation import request_handoff

            operation.result = request_handoff(session, run, step, arguments.model_dump())
            operation.status = "applied"
        elif call["name"] == "workbench_change_agents":
            plan, mode = compile_changes(session, actor, arguments)
            units = len(plan["changes"])
            quotas(session, actor, units)
            operation.plan, operation.unit_count = plan, units
            if mode == "ask":
                operation.status = "pending"
                operation.result = {"status": "pending", "message": "变更需要用户确认，尚未应用。"}
            else:
                operation.result = apply_plan(session, actor, plan)
                operation.status = "applied"
        else:
            operation.result = execute_read(session, actor, call["name"], arguments.model_dump())
            operation.status = "applied"
    except ValidationError:
        operation.result = {
            "status": "failed",
            "code": "tool_arguments",
            "message": "工具参数不符合声明格式，请检查必填字段、版本号及可修改字段。",
        }
        operation.status = "failed"
    except DomainError as exc:
        operation.result = failure(exc)
        operation.status = operation.result["status"]
    operation.digest = operation_digest(operation)
    session.add(operation)
    session.flush()
    write_audit(
        session,
        "tool." + operation.tool_name,
        {
            "pending": "平台变更等待确认",
            "applied": "平台工具操作已执行",
            "denied": "平台工具操作未获授权",
            "failed": "平台工具操作失败",
        }.get(operation.status, "平台工具操作"),
        {"operation_id": operation.id, "run_id": run.id, "status": operation.status},
        actor_id=actor.agent_id,
    )
    return operation


def settle_pending(session: Session, operation: ToolOperation):
    run = session.get(IssueRun, operation.issue_run_id)
    if run.status not in {"running", "paused", "pause_requested"}:
        raise DomainError("run_stopped", "任务已结束或取消，待确认操作失效", 403)
    if operation.expires_at <= now():
        raise DomainError("approval_expired", "待确认操作已过期，请重新提出变更", 403)
    if operation.digest != operation_digest(operation):
        raise Conflict("变更内容与原始确认摘要不一致")
    actor = actor_for(session, run, session.get(RunStep, operation.step_id))
    quotas(session, actor, operation.unit_count, exclude_id=operation.id)
    recheck_plan(session, actor, operation.plan)
    return actor


def decide(session: Session, operation_id: str, decision: str, expected_digest: str) -> dict:
    lock_graph(session)
    operation = session.get(ToolOperation, operation_id)
    if operation is None:
        raise NotFound("待确认操作")
    if operation.digest != expected_digest:
        raise Conflict("变更摘要已变化，请重新查看")
    if operation.status != "pending":
        if operation.status == "applied" and decision == "approve":
            return describe_operation(session, operation)
        raise Conflict("该操作已处理，不能重复确认")
    operation.decided_at = now()
    if decision == "reject":
        operation.status = "rejected"
        operation.result = {
            "status": "rejected",
            "message": "用户拒绝了本次变更，请勿重复提交相同变更。",
        }
    else:
        try:
            actor = settle_pending(session, operation)
            operation.result = apply_plan(session, actor, operation.plan)
            operation.status = "applied"
        except DomainError as exc:
            operation.result = failure(exc)
            operation.status = operation.result["status"]
    write_audit(
        session,
        "approval." + decision,
        "处理平台变更确认",
        {"operation_id": operation.id, "status": operation.status},
    )
    return describe_operation(session, operation)


def reconcile_approvals(session: Session):
    # Read states after acquiring the same lock used by approval and cancellation.
    lock_graph(session)
    pending = list(session.scalars(select(ToolOperation).where(ToolOperation.status == "pending")))
    waiting_runs = list(
        session.scalars(
            select(IssueRun).where(
                IssueRun.status == "paused", IssueRun.finish_reason == "approval_required"
            )
        )
    )
    for operation in pending:
        try:
            settle_pending(session, operation)
        except DomainError as exc:
            operation.result, operation.status, operation.decided_at = failure(exc), "denied", now()
            write_audit(
                session,
                "approval.invalidated",
                "待确认操作已失效",
                {"operation_id": operation.id, "reason": exc.code},
            )
    for run in waiting_runs:
        count = session.scalar(
            select(func.count())
            .select_from(ToolOperation)
            .where(ToolOperation.issue_run_id == run.id, ToolOperation.status == "pending")
        )
        from workbench.conversations.models import Conversation

        conversation = (
            session.get(Conversation, run.conversation_id) if run.conversation_id else None
        )
        if count == 0 and (
            conversation is None
            or conversation.kind == "private"
            or conversation.stage == "running"
        ):
            run.status, run.error, run.finish_reason = "queued", None, None


def describe_operation(session: Session, operation: ToolOperation, *, details=True) -> dict:
    from workbench.catalog.models import Agent
    from workbench.conversations.models import Conversation

    agent = session.get(Agent, operation.agent_id)
    conversation = (
        session.get(Conversation, operation.conversation_id) if operation.conversation_id else None
    )
    result = {
        "id": operation.id,
        "agent_id": operation.agent_id,
        "agent_name": agent.name,
        "conversation_id": operation.conversation_id,
        "conversation_title": conversation.title if conversation else None,
        "run_id": operation.issue_run_id,
        "tool_name": operation.tool_name,
        "status": operation.status,
        "digest": operation.digest,
        "created_at": operation.created_at,
        "expires_at": operation.expires_at,
        "result": operation.result
        if operation.tool_name == "workbench_change_agents" or operation.status != "applied"
        else {"status": "applied"},
    }
    if details:
        result.update(plan=operation.plan, policy_snapshot=operation.policy_snapshot)
    return result
