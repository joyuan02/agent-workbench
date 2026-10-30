"""Paginated invocations with attempt-level detail; no history enters model input."""

import base64
import json
import math

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import aliased

from workbench.catalog.models import Agent, AgentVersion
from workbench.conversations.models import Conversation
from workbench.errors import DomainError, NotFound
from workbench.issues.identity import task_code
from workbench.issues.models import Issue
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunEvent, RunStep, StepAttempt


def invocation_status():
    return case(
        (Artifact.output_slot.like("interrupted-%"), "cancelled"),
        (RunStep.status == "succeeded", "succeeded"),
        (RunStep.status == "failed", "failed"),
        (IssueRun.status.in_(("cancelled", "cancel_requested")), "cancelled"),
        (IssueRun.status.in_(("paused", "pause_requested")), "paused"),
        (IssueRun.status == "partial", "blocked"),
        (IssueRun.status == "failed", "failed"),
        (IssueRun.status == "queued", "queued"),
        else_="running",
    )


def history_query(agent_id):
    stats = (
        select(
            StepAttempt.step_id.label("step_id"),
            func.min(StepAttempt.started_at).label("started_at"),
            func.max(StepAttempt.finished_at).label("finished_at"),
            func.count().label("calls"),
            func.min(StepAttempt.number).label("first_number"),
        )
        .group_by(StepAttempt.step_id)
        .subquery()
    )
    initial = aliased(StepAttempt)
    frozen_version = aliased(AgentVersion)
    query = select(
        RunStep,
        IssueRun,
        AgentRun,
        AgentVersion,
        Conversation,
        Issue,
        stats.c.started_at,
        stats.c.finished_at,
        stats.c.calls,
        invocation_status().label("activity_status"),
        initial.request["actor_name"].as_string(),
        frozen_version.version,
    )
    query = (
        query.select_from(RunStep)
        .join(
            AgentRun,
            and_(AgentRun.issue_run_id == RunStep.issue_run_id, AgentRun.slot == RunStep.slot),
        )
        .join(AgentVersion, AgentVersion.id == AgentRun.agent_version_id)
        .join(IssueRun, IssueRun.id == RunStep.issue_run_id)
        .join(stats, stats.c.step_id == RunStep.id)
        .join(initial, and_(initial.step_id == RunStep.id, initial.number == stats.c.first_number))
        .outerjoin(
            frozen_version, frozen_version.id == initial.request["agent_version_id"].as_string()
        )
    )
    query = (
        query.outerjoin(
            Conversation,
            or_(
                Conversation.id == IssueRun.conversation_id,
                and_(
                    IssueRun.conversation_id.is_(None), Conversation.issue_id == IssueRun.issue_id
                ),
            ),
        )
        .outerjoin(Issue, Issue.id == IssueRun.issue_id)
        .outerjoin(
            Artifact, and_(Artifact.producer_step_id == RunStep.id, Artifact.is_current.is_(True))
        )
        .where(AgentVersion.agent_id == agent_id)
    )
    return query, stats


def require_agent(session, agent_id):
    agent = session.get(Agent, agent_id)
    if not agent:
        raise NotFound("智能体")
    return agent


def source_for(run, step):
    definitions = {item["key"]: item for item in run.manifest.get("steps", [])}
    definition = definitions.get(step.key, {})
    parents = [definitions[key] for key in step.input_step_keys if key in definitions]
    if definition.get("delegated_from"):
        parent = definitions.get(definition["delegated_from"], {})
        return {
            "kind": "agent_handoff",
            "names": [parent.get("name", "智能体")],
            "step_keys": [definition["delegated_from"]],
        }
    if parents:
        return {
            "kind": "planned_handoff",
            "names": list(
                dict.fromkeys(
                    parent.get("name", parent.get("slot", "前序步骤")) for parent in parents
                )
            ),
            "step_keys": step.input_step_keys,
        }
    return {"kind": "user", "names": ["用户"], "step_keys": []}


def describe_invocation(row):
    (
        step,
        run,
        actor,
        version,
        conversation,
        issue,
        started,
        finished,
        calls,
        status,
        frozen_name,
        frozen_version,
    ) = row
    return {
        "id": step.id,
        "run_id": run.id,
        "workflow_id": run.workflow_run_id,
        "step_key": step.key,
        "phase": step.phase,
        "status": status,
        "started_at": started,
        "finished_at": finished if status in ("succeeded", "failed", "cancelled") else None,
        "call_count": calls,
        "agent_name": frozen_name or actor.snapshot.get("name", ""),
        "agent_version": frozen_version or version.version,
        "task_code": task_code(issue),
        "task_title": run.manifest["title"],
        "task_deleted": bool(issue and issue.deleted_at is not None),
        "conversation_id": conversation.id if conversation else None,
        "kind": conversation.kind if conversation else "workspace",
        "source": source_for(run, step),
    }


def list_history(
    session, agent_id, *, task="", status=None, after=None, until=None, cursor=None, limit=30
):
    agent = require_agent(session, agent_id)
    query, stats = history_query(agent_id)
    if task.strip():
        term = task.strip()
        if term.upper().startswith("MAC-") and term[4:].isdigit():
            query = query.where(Issue.task_number == int(term[4:]))
        else:
            query = query.where(
                or_(
                    Issue.title.contains(term, autoescape=True),
                    Conversation.title.contains(term, autoescape=True),
                    IssueRun.manifest["title"].as_string().contains(term, autoescape=True),
                )
            )
    if status:
        query = query.where(invocation_status() == status)
    if after is not None:
        query = query.where(stats.c.started_at >= after)
    if until is not None:
        query = query.where(stats.c.started_at < until)
    if cursor:
        try:
            stamp, identity = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
            if (
                not isinstance(stamp, (int, float))
                or isinstance(stamp, bool)
                or not math.isfinite(stamp)
                or not isinstance(identity, str)
                or not identity
            ):
                raise ValueError()
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
            raise DomainError("history_cursor", "无效的运行历史游标", 400) from exc
        query = query.where(
            or_(
                stats.c.started_at < stamp, and_(stats.c.started_at == stamp, RunStep.id < identity)
            )
        )
    rows = list(
        session.execute(
            query.order_by(stats.c.started_at.desc(), RunStep.id.desc()).limit(limit + 1)
        )
    )
    selected = rows[:limit]
    next_cursor = (
        base64.urlsafe_b64encode(
            json.dumps([selected[-1][6], selected[-1][0].id]).encode()
        ).decode()
        if len(rows) > limit
        else None
    )
    return {
        "agent_id": agent.id,
        "agent_name": agent.name,
        "agent_deleted": agent.deleted_at is not None,
        "items": [describe_invocation(row) for row in selected],
        "next_cursor": next_cursor,
    }


def history_detail(session, agent_id, step_id):
    require_agent(session, agent_id)
    query, _ = history_query(agent_id)
    row = session.execute(query.where(RunStep.id == step_id)).first()
    if row is None:
        raise NotFound("此智能体的运行记录")
    result = describe_invocation(row)
    step, run = row[0], row[1]
    attempts = list(
        session.scalars(
            select(StepAttempt).where(StepAttempt.step_id == step.id).order_by(StepAttempt.number)
        )
    )
    versions = {
        v.id: v.version
        for v in session.scalars(
            select(AgentVersion).where(
                AgentVersion.id.in_(
                    [
                        a.request.get("agent_version_id")
                        for a in attempts
                        if a.request.get("agent_version_id")
                    ]
                )
            )
        )
    }
    result["attempts"] = [
        {
            "number": a.number,
            "status": a.status,
            "started_at": a.started_at,
            "finished_at": a.finished_at,
            "error": a.error,
            "usage": a.usage,
            "diagnostics": a.tool_response.get("diagnostics", {}),
            "partial_response": (a.response or "")[:12000] if a.status == "failed" else "",
            "agent_version": versions.get(a.request.get("agent_version_id")),
            "model": a.request.get("model_spec", {}),
            "input_ids": a.request.get("input_ids", []),
            "skill_ids": a.request.get("skill_ids", []),
            "capabilities": a.request.get("capabilities", []),
            "configuration_resolution": a.request.get("configuration_resolution"),
            "runtime_driver": a.request.get("runtime_driver"),
        }
        for a in attempts
    ]
    result["artifact_id"] = session.scalar(
        select(Artifact.id).where(
            Artifact.producer_step_id == step.id, Artifact.is_current.is_(True)
        )
    )
    events = list(
        session.scalars(
            select(RunEvent).where(RunEvent.issue_run_id == run.id).order_by(RunEvent.id)
        )
    )
    allowed = {
        "step_started",
        "step_failed",
        "artifact_published",
        "retry_requested",
        "handoff_scheduled",
        "handoff_denied",
    }
    result["events"] = [
        {"id": e.id, "kind": e.kind, "created_at": e.created_at, "payload": e.payload}
        for e in events
        if e.kind in allowed
        and (
            e.payload.get("step") == step.key
            or e.payload.get("source") == step.key
            or step.key in e.payload.get("steps", [])
        )
    ]
    return result
