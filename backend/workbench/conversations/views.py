from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    Material,
    Message,
    TaskCycle,
    TaskTransition,
)
from workbench.conversations.registry import describe_member, get_members
from workbench.errors import NotFound
from workbench.issues.models import Issue
from workbench.runtime.models import IssueRun


def describe_conversation(session: Session, item: Conversation) -> dict:
    issue = session.get(Issue, item.issue_id) if item.issue_id else None
    cycle = session.get(TaskCycle, item.active_cycle_id) if item.active_cycle_id else None
    last = (
        session.get(ConversationExecution, item.active_task_execution_id)
        if item.active_task_execution_id
        else None
    )
    last = last or session.scalar(
        select(ConversationExecution)
        .where(
            ConversationExecution.conversation_id == item.id,
            ConversationExecution.workflow_id.is_not(None),
        )
        .order_by(ConversationExecution.created_at.desc())
        .limit(1)
    )
    run = (
        session.scalar(select(IssueRun).where(IssueRun.workflow_run_id == last.workflow_id))
        if last
        else None
    )
    from workbench.issues.identity import task_code
    from workbench.project_workflows.models import ProjectWorkflowRun
    from workbench.project_workflows.reservations import reservation_for

    reservation = reservation_for(session, item.id) if item.kind == "workspace" else None
    project_run = session.get(ProjectWorkflowRun, reservation.run_id) if reservation else None

    return {
        "id": item.id,
        "project_workflow": {
            "run_id": reservation.run_id,
            "workflow_id": project_run.project_workflow_id,
            "node_key": reservation.node_key,
        }
        if project_run
        else None,
        "task_code": task_code(issue),
        "deleted_at": issue.deleted_at if issue else None,
        "active_task_execution_id": item.active_task_execution_id,
        "kind": item.kind,
        "project_id": item.project_id,
        "use_project_background": item.use_project_background,
        "issue_id": item.issue_id,
        "title": item.title,
        "description": item.description,
        "revision": item.revision,
        "archived": item.archived,
        "stage": item.stage,
        "owner_agent_id": item.owner_agent_id,
        "description_mentions": item.description_mentions,
        "run_settings": item.run_settings,
        "call_budget": {"used": cycle.used_calls, "max": cycle.max_calls} if cycle else None,
        "cycle_execution_mode": cycle.execution_mode if cycle else None,
        "execution_status": run.status if run else last.status if last else None,
        "execution_error": run.error if run else None,
        "parent_issue_id": issue.parent_id if issue else None,
        "created_at": item.created_at,
        "members": [describe_member(session, m) for m in get_members(session, item.id)],
    }


def describe_message(item: Message, session: Session) -> dict:
    from workbench.common import fingerprint
    from workbench.runtime.delivery_checks import receipt_only
    from workbench.runtime.delivery_publication import input_staleness
    from workbench.runtime.models import Artifact

    artifact = session.get(Artifact, item.artifact_id) if item.artifact_id else None
    execution = (
        session.scalar(
            select(ConversationExecution).where(ConversationExecution.source_message_id == item.id)
        )
        if item.role == "user"
        else None
    )
    return {
        "has_attachment_evidence": bool(
            execution
            and execution.inputs.get("attachment_refs")
            or artifact
            and artifact.validation.get("attachment_context")
        ),
        "attachment_citations": [
            {
                k: c[k]
                for k in ("id", "href", "name", "version", "locator", "position_verified")
                if k in c
            }
            for c in (artifact.validation.get("attachment_citations", []) if artifact else [])
        ],
        "source_hash": artifact.content_hash if artifact else fingerprint(item.content),
        "delivery": {
            "version": artifact.version,
            "is_current": artifact.is_current,
            "stale_inputs": input_staleness(session, artifact),
            "receipt_only": receipt_only(item.content),
            "validation": artifact.validation,
            "input_refs": artifact.input_refs,
        }
        if artifact
        else None,
        "id": item.id,
        "role": item.role,
        "author_name": item.author_name,
        "content": item.content,
        "member_id": item.member_id,
        "references": item.references,
        "attachment_refs": execution.inputs.get("attachment_refs", []) if execution else [],
        "artifact_id": item.artifact_id,
        "step_id": item.step_id,
        "created_at": item.created_at,
    }


def describe_material(item: Material) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "content_hash": item.content_hash,
        "created_at": item.created_at,
    }


def describe_execution(session: Session, item: ConversationExecution) -> dict:
    run = (
        session.scalar(select(IssueRun).where(IssueRun.workflow_run_id == item.workflow_id))
        if item.workflow_id
        else None
    )
    from workbench.conversations.activity import step_details

    steps = step_details(session, item, run)
    conversation = session.get(Conversation, item.conversation_id)
    from workbench.conversations.task_plan import recoverable_in_current_round
    from workbench.issues.identity import deleted_task

    recoverable = recoverable_in_current_round(conversation, item) and not deleted_task(
        session, conversation
    )
    from workbench.runtime.execution_policy import policy_view, protected
    from workbench.runtime.usage import summarize_usage

    protection = bool(run and run.status == "paused" and protected(run))
    policy = policy_view(run, item.plan)
    cycle = session.get(TaskCycle, item.plan.get("cycle_id")) if item.plan.get("cycle_id") else None
    policy["cycle_call_limit"] = (
        cycle.max_calls if cycle and cycle.execution_mode != "auto" else None
    )
    from workbench.resources.web_accounting import summary as research_summary

    research = research_summary(session, run)

    return {
        "research_summary": research,
        "can_research_recheck": bool(
            run
            and research
            and not conversation.archived
            and not deleted_task(session, conversation)
            and run.status
            not in (
                "queued",
                "running",
                "waiting_dependencies",
                "pause_requested",
                "paused",
                "cancel_requested",
            )
            and not item.plan.get("superseded_by")
        ),
        "usage_summary": summarize_usage(session, run.id) if run else None,
        "execution_policy": policy,
        "can_continue": bool(
            protection
            and recoverable
            and not item.plan.get("superseded_by")
            and not conversation.archived
        ),
        "continuation": {
            "blocked_reason": research.get("continuation_blocked") if research else None,
            "retry_after_seconds": research.get("retry_after_seconds", 0) if research else 0,
            "reason": run.finish_reason,
            "additional_calls": run.manifest["config"].get(
                "call_slice_calls", item.plan.get("max_calls", 12)
            )
            if run.finish_reason == "budget_exhausted"
            and policy["call_limit"] is not None
            and run.used_calls >= policy["call_limit"]
            else None,
            "additional_task_calls": run.manifest["config"].get(
                "cycle_slice_calls", cycle.max_calls
            )
            if run.finish_reason == "budget_exhausted"
            and cycle
            and cycle.execution_mode != "auto"
            and cycle.used_calls >= cycle.max_calls
            else None,
            "additional_seconds": policy["time_slice_seconds"]
            if run.finish_reason == "task_time_budget"
            else None,
        }
        if protection
        else None,
        "memory_revision": (item.inputs.get("memory") or {}).get("revision"),
        "id": item.id,
        "source_message_id": item.source_message_id,
        "conversation_id": item.conversation_id,
        "workflow_id": item.workflow_id,
        "run_id": run.id if run else None,
        "status": run.status if run else item.status,
        "error": run.error if run else item.error,
        "finish_reason": run.finish_reason if run else None,
        "created_at": item.created_at,
        "context_mode": item.inputs["mode"],
        "history_count": len(item.inputs["history"]),
        "wait_for": item.inputs["wait_for"],
        "reference_count": len(item.inputs["references"])
        + len(item.inputs.get("attachment_refs", [])),
        "used_calls": run.used_calls if run else 0,
        "max_calls": item.plan.get("max_calls", 0),
        "steps": steps,
        "progress": {
            "delivered": sum(
                s["status"] in ("succeeded", "skipped") and s.get("delivery_status") != "missing"
                for s in steps
            ),
            "total": len(steps),
        },
        "can_retry": recoverable
        and not item.plan.get("superseded_by")
        and (run.status if run else item.status) in ("failed", "partial"),
        "can_rerun": bool(
            recoverable
            and run
            and run.status
            not in (
                "queued",
                "running",
                "paused",
                "pause_requested",
                "waiting_dependencies",
                "cancel_requested",
            )
            and not item.plan.get("superseded_by")
        ),
        "is_current_plan": conversation.active_task_execution_id == item.id,
        "cycle_id": item.plan.get("cycle_id"),
        "superseded_by": item.plan.get("superseded_by"),
        "invalidated_step_keys": item.plan.get("invalidated_step_keys", []),
        "operation": item.plan.get("operation"),
        "target_execution_id": item.plan.get("target_execution_id"),
    }


def list_messages(
    session: Session, conversation_id: str, before: str | None = None, limit: int = 100
) -> dict:
    query = select(Message.id, func.length(Message.content)).where(
        Message.conversation_id == conversation_id
    )
    if before:
        cursor = session.get(Message, before)
        if cursor is None or cursor.conversation_id != conversation_id:
            raise NotFound("消息游标")
        query = query.where(
            or_(
                Message.created_at < cursor.created_at,
                and_(Message.created_at == cursor.created_at, Message.id < cursor.id),
            )
        )
    candidates = session.execute(
        query.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit + 1)
    ).all()
    from workbench.policies import MAX_MESSAGE_PAGE_BYTES

    ids = []
    reserved = 0
    for identity, characters in candidates[:limit]:
        # Fetch body bytes only for this page. A single long delivery is returned
        # whole; subsequent messages continue on the next cursor page.
        size = characters * 4
        if ids and reserved + size > MAX_MESSAGE_PAGE_BYTES:
            break
        ids.append(identity)
        reserved += size
    messages = (
        list(
            session.scalars(
                select(Message).where(Message.id.in_(ids)).order_by(Message.created_at, Message.id)
            )
        )
        if ids
        else []
    )
    return {
        "messages": [describe_message(m, session) for m in messages],
        "has_more": len(candidates) > len(ids),
    }


def conversation_detail(session: Session, item: Conversation, *, streams=True) -> dict:
    result = describe_conversation(session, item)
    result.update(list_messages(session, item.id))
    result["executions"] = [
        describe_execution(session, e)
        for e in session.scalars(
            select(ConversationExecution)
            .where(ConversationExecution.conversation_id == item.id)
            .order_by(ConversationExecution.created_at.desc())
            .limit(50)
        )
    ]
    if item.active_task_execution_id and not any(
        e["id"] == item.active_task_execution_id for e in result["executions"]
    ):
        active_execution = session.get(ConversationExecution, item.active_task_execution_id)
        if active_execution:
            result["executions"].append(describe_execution(session, active_execution))
    from workbench.runtime.models import ACTIVE_STATUSES

    for active in session.scalars(
        select(ConversationExecution)
        .join(IssueRun, IssueRun.workflow_run_id == ConversationExecution.workflow_id)
        .where(
            ConversationExecution.conversation_id == item.id, IssueRun.status.in_(ACTIVE_STATUSES)
        )
    ):
        if not any(e["id"] == active.id for e in result["executions"]):
            result["executions"].append(describe_execution(session, active))
    from workbench.conversations.activity import participant_activity
    from workbench.runtime.streaming import describe_streams

    result["stream_drafts"] = describe_streams(session, item.id) if streams else []
    controllable = [
        e
        for e in result["executions"]
        if e["status"]
        in {
            "running",
            "queued",
            "waiting_dependencies",
            "pause_requested",
            "paused",
            "cancel_requested",
        }
        and not e.get("superseded_by")
    ]
    control = next(
        (
            e
            for e in controllable
            if e["status"] in {"running", "pause_requested", "cancel_requested"}
        ),
        None,
    )
    control = (
        control
        or next((e for e in controllable if e["id"] == item.active_task_execution_id), None)
        or next(iter(controllable), None)
    )
    result["control_execution_id"] = control["id"] if control else None
    result["queued_execution_count"] = sum(e["status"] == "queued" for e in controllable)
    result["participants"] = participant_activity(item, result["members"], result["executions"])
    current = next(
        (e for e in result["executions"] if e["id"] == item.active_task_execution_id), None
    )
    result["task_progress"] = current["progress"] if current else {"delivered": 0, "total": 0}
    if not current and item.kind == "workspace":
        from workbench.conversations.preparation import prepared_activity

        prepared_activity(session, item, result)
    from workbench.conversations.preflight import warnings_for

    if current:
        source = session.get(ConversationExecution, item.active_task_execution_id)
        result["preflight_warnings"] = warnings_for(
            session, item, {**source.plan, "steps": current["steps"]}
        )
    else:
        result.setdefault("preflight_warnings", [])
    result["materials"] = [
        describe_material(m)
        for m in session.scalars(
            select(Material)
            .where(Material.conversation_id == item.id)
            .order_by(Material.created_at)
        )
    ]
    result["transitions"] = [
        {"id": t.id, "from_stage": t.from_stage, "to_stage": t.to_stage, "created_at": t.created_at}
        for t in session.scalars(
            select(TaskTransition)
            .where(TaskTransition.conversation_id == item.id)
            .order_by(TaskTransition.created_at.desc())
            .limit(30)
        )
    ]
    result["legacy_workflow_ids"] = (
        list(
            session.scalars(
                select(IssueRun.workflow_run_id)
                .where(IssueRun.issue_id == item.issue_id, IssueRun.conversation_id.is_(None))
                .order_by(IssueRun.created_at.desc())
                .limit(30)
            )
        )
        if item.issue_id
        else []
    )
    from workbench.runtime.activity import current_activity

    live = current_activity(session, [p["agent_id"] for p in result["participants"]])
    for participant in result["participants"]:
        participant["active_tasks"] = live.get(participant["agent_id"], [])
    return result
