"""Filtered evidence views and revision-checked operational repairs."""

import json
import re

from sqlalchemy import func, select, update

from workbench.common import fingerprint, now
from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    ConversationMember,
    Message,
)
from workbench.errors import Conflict, DomainError
from workbench.issues.identity import assert_available, task_code
from workbench.issues.models import Issue
from workbench.permissions.policy import actor_for, write_audit
from workbench.resources.models import DiagnosticCase, RepairPlan
from workbench.resources.scopes import active_case
from workbench.runtime.failures import attempt_failure
from workbench.runtime.models import IssueRun, RunEvent, RunStep, StepAttempt

_SECRET = re.compile(
    r"(?i)(Bearer\s+\S+|(?:sk-|tvly-)[A-Za-z0-9_-]{12,}|(?:api[_ -]?key|password|密码|authorization)\s*[:=]\s*[^\s,;]+)"
)
_DIAGNOSTICS = {
    "http_status",
    "request_id",
    "response_id",
    "protocol",
    "finish_reason",
    "elapsed_seconds",
    "request_sent",
    "retry_after_seconds",
    "error_code",
    "first_content_seconds",
    "first_data_seconds",
    "first_thinking_seconds",
    "first_tool_pending_seconds",
}


def redact(value):
    if isinstance(value, str):
        return _SECRET.sub("[已隐藏凭据]", value)[:16000]
    if isinstance(value, list):
        return [redact(v) for v in value[:100]]
    if isinstance(value, dict):
        return {
            k: redact(v)
            for k, v in value.items()
            if not re.search(r"(?i)(credential|api_key|authorization|cookie|secret|password)", k)
        }
    return value


def describe_case(session, case):
    target = session.get(Conversation, case.target_conversation_id)
    issue = session.get(Issue, target.issue_id) if target and target.issue_id else None
    return {
        "id": case.id,
        "source_conversation_id": case.source_conversation_id,
        "agent_id": case.agent_id,
        "target_conversation_id": case.target_conversation_id,
        "target_run_id": case.target_run_id,
        "target_title": target.title if target else "已删除",
        "task_code": task_code(issue),
        "categories": case.categories,
        "actions": case.actions,
        "step_ids": case.step_ids,
        "expires_at": case.expires_at,
        "revision": case.revision,
        "max_reads": case.max_reads,
        "used_reads": case.used_reads,
        "allow_egress": case.allow_egress,
        "active": not case.revoked_at and case.expires_at > now(),
    }


def create_case(session, data):
    from workbench.catalog.models import AgentVersion
    from workbench.issues.service import lock_graph

    lock_graph(session)
    source = session.get(Conversation, data.source_conversation_id)
    target = session.get(Conversation, data.target_conversation_id)
    if not source or source.kind != "private" or not target or target.kind != "workspace":
        raise DomainError("case_target", "请从私聊关联一个工作区任务")
    assert_available(session, source)
    assert_available(session, target)
    members = session.scalars(
        select(ConversationMember).where(
            ConversationMember.conversation_id == source.id, ConversationMember.active.is_(True)
        )
    )
    if data.agent_id not in {
        session.get(AgentVersion, m.agent_version_id).agent_id for m in members
    }:
        raise DomainError("case_agent", "所选智能体不是本私聊成员")
    run = (
        session.get(IssueRun, data.target_run_id)
        if data.target_run_id
        else session.scalar(
            select(IssueRun)
            .where(IssueRun.conversation_id == target.id)
            .order_by(IssueRun.created_at.desc(), IssueRun.id.desc())
            .limit(1)
        )
    )
    if run and run.conversation_id != target.id:
        raise DomainError("case_target", "运行不属于目标任务")
    if data.step_ids:
        valid = set(
            session.scalars(
                select(RunStep.id).where(RunStep.issue_run_id == (run.id if run else ""))
            )
        )
        if not set(data.step_ids).issubset(valid):
            raise DomainError("case_steps", "步骤不属于本次目标运行")
    case = DiagnosticCase(
        source_conversation_id=source.id,
        agent_id=data.agent_id,
        target_conversation_id=target.id,
        target_run_id=run.id if run else None,
        categories=list(dict.fromkeys(data.categories)),
        actions=list(dict.fromkeys(data.actions)),
        step_ids=data.step_ids,
        max_reads=data.max_reads,
        allow_egress=data.allow_egress,
        expires_at=now() + data.expires_in_seconds,
    )
    session.add(case)
    session.flush()
    write_audit(session, "diagnostics.grant", "关联任务诊断范围", describe_case(session, case))
    return describe_case(session, case)


def bound_case(session, run, step, identity):
    actor = actor_for(session, run, step)
    snapshot = next(
        (c for c in run.manifest.get("inputs", {}).get("cases", []) if c["id"] == identity), None
    )
    if not snapshot:
        raise DomainError("case_scope", "诊断范围未关联本次执行", 403)
    return active_case(
        session,
        identity,
        run.conversation_id,
        revision=snapshot["revision"],
        agent_id=actor.agent_id,
    )


def inspect(session, run, step, args):
    case = bound_case(session, run, step, args.case_id)
    if args.section not in case.categories:
        raise DomainError("case_category", "本次授权不包含该类资料", 403)
    if (
        session.execute(
            update(DiagnosticCase)
            .where(
                DiagnosticCase.id == case.id, DiagnosticCase.used_reads < DiagnosticCase.max_reads
            )
            .values(used_reads=DiagnosticCase.used_reads + 1)
        ).rowcount
        != 1
    ):
        raise DomainError("case_budget", "本次诊断读取额度已用尽", 403)
    target = session.get(Conversation, case.target_conversation_id)
    target_run = session.get(IssueRun, case.target_run_id) if case.target_run_id else None
    steps = (
        list(
            session.scalars(
                select(RunStep)
                .where(RunStep.issue_run_id == case.target_run_id)
                .order_by(RunStep.ordinal, RunStep.key)
            )
        )
        if target_run
        else []
    )
    allowed = {s.id for s in steps if not case.step_ids or s.id in case.step_ids}
    if args.step_id and args.step_id not in allowed:
        raise DomainError("case_steps", "步骤不在授权范围", 403)
    if args.step_id:
        allowed = {args.step_id}
    base = {
        "case_id": case.id,
        "target_run_id": case.target_run_id,
        "observed_at": now(),
        "timezone": "UTC",
        "section": args.section,
        "coverage": "仅反映已记录且获授权的数据；不证明唯一根因或远端内部状态",
    }
    if args.section == "summary":
        result = {
            "title": target.title,
            "stage": target.stage,
            "status": target_run.status if target_run else "not_started",
            "finish_reason": target_run.finish_reason if target_run else None,
            "steps": [
                {"id": s.id, "key": s.key, "status": s.status, "attempt_count": s.attempt_count}
                for s in steps
                if s.id in allowed
            ],
        }
    elif args.section == "events":
        rows = (
            list(
                session.scalars(
                    select(RunEvent)
                    .where(RunEvent.issue_run_id == case.target_run_id, RunEvent.id > args.cursor)
                    .order_by(RunEvent.id)
                    .limit(200)
                )
            )
            if target_run
            else []
        )
        keys = {s.key for s in steps if s.id in allowed}
        visible = [
            e
            for e in rows
            if (not e.payload.get("step_id") or e.payload["step_id"] in allowed)
            and (not e.payload.get("step") or e.payload["step"] in keys)
        ]
        visible = visible[: args.limit]
        result = {
            "events": [
                {
                    "id": e.id,
                    "kind": e.kind,
                    "created_at": e.created_at,
                    "payload": {
                        k: v
                        for k, v in e.payload.items()
                        if k
                        in {
                            "step",
                            "step_id",
                            "status",
                            "reason",
                            "error",
                            "attempt",
                            "count",
                            "capability_id",
                            "operation_id",
                        }
                    },
                }
                for e in visible
            ],
            "next_cursor": visible[-1].id
            if len(visible) == args.limit
            else rows[-1].id
            if rows
            else args.cursor,
        }
    elif args.section == "content":
        rows = list(
            session.scalars(
                select(Message)
                .where(Message.conversation_id == target.id, Message.case_ids == [])
                .order_by(Message.created_at, Message.id)
            )
        )
        rows = [m for m in rows if not m.step_id or m.step_id in allowed]
        page = rows[args.cursor : args.cursor + args.limit]
        result = {
            "messages": [
                {
                    "id": m.id,
                    "author": m.author_name,
                    "content": m.content,
                    "artifact_id": m.artifact_id,
                }
                for m in page
            ],
            "next_cursor": args.cursor + len(page),
            "total": len(rows),
        }
    else:
        attempts = (
            list(
                session.scalars(
                    select(StepAttempt)
                    .where(StepAttempt.step_id.in_(allowed))
                    .order_by(StepAttempt.started_at, StepAttempt.id)
                )
            )
            if allowed
            else []
        )
        page = attempts[args.cursor : args.cursor + args.limit]
        values = []
        for a in page:
            value = {
                "attempt_id": a.id,
                "step_id": a.step_id,
                "number": a.number,
                "status": a.status,
                "started_at": a.started_at,
                "finished_at": a.finished_at,
            }
            if args.section == "technical":
                from workbench.capabilities.models import CapabilityOperation

                operations = session.scalars(
                    select(CapabilityOperation)
                    .where(CapabilityOperation.attempt_id == a.id)
                    .order_by(CapabilityOperation.created_at)
                    .limit(30)
                )
                value.update(
                    failure=attempt_failure(a),
                    usage=a.usage,
                    operations=[
                        {
                            "id": o.id,
                            "capability_id": o.capability_id,
                            "status": o.status,
                            "parent_operation_id": o.parent_operation_id,
                            "result": {
                                k: v
                                for k, v in o.result.items()
                                if k
                                in (
                                    "status",
                                    "code",
                                    "message",
                                    "exit_code",
                                    "validation",
                                    "remote_session_id",
                                    "remote_stop",
                                    "reason",
                                )
                            },
                        }
                        for o in operations
                    ],
                    remote_stop=a.tool_response.get("remote_stop"),
                    execution_evidence={
                        k: v
                        for k, v in a.tool_response.get("diagnostics", {}).items()
                        if k
                        in (
                            "remote_session_id",
                            "remote_operation_id",
                            "workspace_hash",
                            "profile_hash",
                            "commands",
                            "verification",
                            "token_limit_enforced",
                            "internal_model_calls",
                        )
                    },
                    diagnostics={
                        k: v
                        for k, v in a.tool_response.get("diagnostics", {}).items()
                        if k in _DIAGNOSTICS
                    },
                )
            elif args.section == "configuration":
                value.update(
                    model_spec=a.request.get("model_spec"),
                    configuration_resolution=a.request.get("configuration_resolution"),
                    context_manifest=a.request.get("context_manifest"),
                )
            else:
                messages = []
                for m in a.request.get("messages", [])[:2]:
                    if m.get("role") != "user":
                        continue
                    try:
                        payload = json.loads(m["content"])
                        payload["explicit_references"] = [
                            r
                            for r in payload.get("explicit_references", [])
                            if r.get("conversation_id") == target.id
                        ]
                        payload.pop("diagnostic_cases", None)
                        messages.append(payload)
                    except (ValueError, TypeError):
                        messages.append({"text": "该旧输入无法按来源安全拆分，未返回正文"})
                value["inputs"] = messages
            values.append(value)
        result = {
            "attempts": values,
            "next_cursor": args.cursor + len(page),
            "total": len(attempts),
        }
    write_audit(
        session,
        "diagnostics.read",
        "读取指定任务证据",
        {
            "case_id": case.id,
            "source_run_id": run.id,
            "target_run_id": case.target_run_id,
            "section": args.section,
            "step_id": args.step_id,
        },
        actor_id=case.agent_id,
    )
    return redact({**base, **result})


def target_hash(session, case):
    run = session.get(IssueRun, case.target_run_id) if case.target_run_id else None
    if not run:
        raise DomainError("repair_target", "目标尚无可操作运行")
    target = session.get(Conversation, case.target_conversation_id)
    steps = list(
        session.scalars(select(RunStep).where(RunStep.issue_run_id == run.id).order_by(RunStep.key))
    )
    return fingerprint(
        {
            "run_id": run.id,
            "status": run.status,
            "manifest": run.manifest.get("manifest_hash"),
            "task_revision": target.revision,
            "task_stage": target.stage,
            "active_execution_id": target.active_task_execution_id,
            "steps": [(s.id, s.status, s.attempt_count) for s in steps],
        }
    )


def describe_repair(plan, session=None):
    result = {
        k: getattr(plan, k)
        for k in (
            "id",
            "case_id",
            "action",
            "step_key",
            "reason",
            "target_hash",
            "status",
            "result",
            "revision",
            "created_at",
        )
    }
    if session is not None and plan.status == "applied":
        execution = session.get(ConversationExecution, plan.result.get("execution_id"))
        result["result"] = {
            **plan.result,
            "observed_execution_status": execution.status if execution else "unavailable",
            "observed_at": now(),
            "validation": "state_observed",
            "message": "运行状态已观察；操作生效不等于业务修复已验证。请核对目标产物及检查结果。",
        }
    return result


def propose_repair(session, run, step, args, settings, artifacts):
    case = bound_case(session, run, step, args.case_id)
    count = session.scalar(
        select(func.count()).select_from(RepairPlan).where(RepairPlan.case_id == case.id)
    )
    if count >= 3:
        raise DomainError("repair_budget", "本次诊断最多提出三次修复")
    if args.action == "retry" and not args.step_key:
        raise DomainError("repair_step", "重试必须指定失败步骤，避免重跑全部任务")
    if args.step_key:
        target = session.scalar(
            select(RunStep).where(
                RunStep.issue_run_id == case.target_run_id, RunStep.key == args.step_key
            )
        )
        if not target or (case.step_ids and target.id not in case.step_ids):
            raise DomainError("repair_scope", "修复步骤不在授权范围")
    plan = RepairPlan(
        case_id=case.id,
        source_run_id=run.id,
        action=args.action,
        step_key=args.step_key,
        reason=args.reason,
        target_hash=target_hash(session, case),
    )
    session.add(plan)
    session.flush()
    write_audit(
        session, "repairs.propose", "提出任务修复", describe_repair(plan), actor_id=case.agent_id
    )
    if args.action in case.actions:
        apply_repair(session, plan, settings, artifacts)
    return describe_repair(plan)


def apply_repair(session, plan, settings, artifacts):
    from workbench.conversations.recovery import execute_action
    from workbench.conversations.schemas import ExecutionAction
    from workbench.issues.service import lock_graph

    lock_graph(session)
    if plan.status == "applied":
        return describe_repair(plan)
    if plan.status != "proposed":
        raise Conflict("修复提案已结束")
    case = session.get(DiagnosticCase, plan.case_id)
    active_case(session, case.id, case.source_conversation_id, agent_id=case.agent_id)
    if target_hash(session, case) != plan.target_hash:
        raise Conflict("目标运行已变化，请重新诊断并生成修复提案")
    execution = session.scalar(
        select(ConversationExecution).where(
            ConversationExecution.workflow_id
            == session.get(IssueRun, case.target_run_id).workflow_run_id
        )
    )
    if not execution:
        raise DomainError("repair_legacy", "旧式运行请通过原运行控制操作")
    item = session.get(Conversation, case.target_conversation_id)
    target_run = session.get(IssueRun, case.target_run_id)
    if plan.action == "retry" and item.run_settings.get("max_calls", 12) > target_run.manifest.get(
        "config", {}
    ).get("max_calls", 12):
        raise DomainError(
            "repair_budget_changed", "修复工具不能扩大目标运行预算；请由用户明确调整并操作运行", 403
        )
    result = execute_action(
        session,
        item,
        execution,
        ExecutionAction(action=plan.action, step_key=plan.step_key),
        "repair:" + plan.id,
        settings,
        artifacts,
    )
    plan.status, plan.revision = "applied", plan.revision + 1
    plan.result = {
        "execution_id": result.id,
        "operation_applied": True,
        "validation": "pending",
        "message": "运行操作已提交，需根据后续状态和实际成果确认修复效果",
    }
    write_audit(
        session, "repairs.apply", "执行限定任务修复", describe_repair(plan), actor_id=case.agent_id
    )
    return describe_repair(plan)
