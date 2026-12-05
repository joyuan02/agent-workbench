"""Explicit selected text travels as a versioned note, never as implicit peer history."""

from sqlalchemy import func, or_, select

from workbench.catalog.models import Agent
from workbench.common import fingerprint, now
from workbench.conversations.models import Message
from workbench.errors import Conflict, NotFound
from workbench.issues.identity import assert_available
from workbench.issues.service import lock_graph
from workbench.runtime.delivery_models import ReviewNote
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep


def describe_note(session, note):
    agent = session.get(Agent, note.target_agent_id)
    source = session.get(Artifact, note.source_artifact_id) if note.source_artifact_id else None
    status = note.status
    if status == "queued" and note.target_step_id:
        target = session.get(RunStep, note.target_step_id)
        run = session.get(IssueRun, target.issue_run_id) if target else None
        if (
            not target
            or target.status in ("succeeded", "skipped")
            or (run and run.status in ("cancelled", "cancel_requested"))
        ):
            status = "unavailable"
    return {
        "id": note.id,
        "source_message_id": note.source_message_id,
        "source_artifact_id": note.source_artifact_id,
        "source_version": source.version if source else None,
        "source_hash": note.source_hash,
        "target_agent_id": note.target_agent_id,
        "target_name": agent.name if agent else "已删除智能体",
        "target_step_id": note.target_step_id,
        "delivered_step_id": note.delivered_step_id,
        "body": note.body,
        "status": status,
        "created_at": note.created_at,
        "delivered_at": note.delivered_at,
    }


def create_note(session, item, data, key):
    lock_graph(session)
    assert_available(session, item)
    digest = fingerprint(data.model_dump())
    existing = session.scalar(
        select(ReviewNote).where(
            ReviewNote.conversation_id == item.id, ReviewNote.request_key == key
        )
    )
    if existing:
        if existing.request_hash != digest:
            raise Conflict("同一请求标识不能用于不同的转交意见")
        return existing
    message = session.get(Message, data.source_message_id)
    if not message or message.conversation_id != item.id:
        raise NotFound("当前任务中的来源消息")
    artifact = session.get(Artifact, message.artifact_id) if message.artifact_id else None
    source_hash = artifact.content_hash if artifact else fingerprint(message.content)
    if data.source_hash != source_hash:
        raise Conflict("来源版本已变化，请重新选择意见")
    agent = session.get(Agent, data.target_agent_id)
    if not agent or agent.deleted_at is not None:
        raise NotFound("目标智能体")
    queued = session.scalar(
        select(func.count())
        .select_from(ReviewNote)
        .where(
            ReviewNote.conversation_id == item.id,
            ReviewNote.target_agent_id == agent.id,
            ReviewNote.status == "queued",
        )
    )
    if queued >= 20:
        raise Conflict("该目标已有20条待投递意见，请先取消不需要的意见")
    if data.target_step_id:
        step = session.get(RunStep, data.target_step_id)
        run = session.get(IssueRun, step.issue_run_id) if step else None
        if not run or run.conversation_id != item.id:
            raise NotFound("当前任务中的目标步骤")
        # Same row lock as reserve_attempt: start and note insertion are serialized.
        session.execute(select(IssueRun).where(IssueRun.id == run.id).with_for_update())
        session.refresh(run)
        session.refresh(step)
        actor = session.scalar(
            select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
        )
        if not actor or actor.snapshot.get("agent_id") != agent.id:
            raise Conflict("目标步骤与智能体不匹配")
        if (
            step.attempt_count
            or step.status != "pending"
            or run.status not in ("queued", "running", "paused", "pause_requested")
        ):
            raise Conflict("该步骤已经启动或结束，请选择下次执行，保持当前输入不变")
    note = ReviewNote(
        conversation_id=item.id,
        request_key=key,
        request_hash=digest,
        source_message_id=message.id,
        source_artifact_id=artifact.id if artifact else None,
        source_hash=source_hash,
        target_agent_id=agent.id,
        target_step_id=data.target_step_id,
        body=data.body,
    )
    session.add(note)
    session.flush()
    return note


def notes_for_step(session, run, step):
    if run.manifest.get("project_workflow_run_id") or run.manifest.get("inputs", {}).get(
        "independent_review"
    ):
        return []
    frozen = step.input_bindings.get("notes") if step.input_bindings.get("frozen") else None
    if frozen is not None:
        rows = [session.get(ReviewNote, identity) for identity in frozen]
        return [note for note in rows if note]
    actor = session.scalar(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
    )
    if not actor or not run.conversation_id:
        return []
    return list(
        session.scalars(
            select(ReviewNote)
            .where(
                ReviewNote.conversation_id == run.conversation_id,
                ReviewNote.target_agent_id == actor.snapshot.get("agent_id"),
                ReviewNote.status == "queued",
                or_(
                    ReviewNote.target_step_id == step.id,
                    (ReviewNote.target_step_id.is_(None))
                    & (ReviewNote.created_at <= run.created_at),
                ),
            )
            .order_by(ReviewNote.created_at, ReviewNote.id)
            .limit(20)
        )
    )


def bind_notes(session, run, step, request, attempt):
    selected = notes_for_step(session, run, step)
    if {n.id for n in selected} != set(request.get("note_ids", [])):
        return False
    for note in selected:
        if note.status == "queued":
            note.status, note.delivered_step_id, note.delivered_attempt_id, note.delivered_at = (
                "delivered",
                step.id,
                attempt.id,
                now(),
            )
    return True


def cancel_note(session, item, note_id):
    lock_graph(session)
    assert_available(session, item)
    note = session.get(ReviewNote, note_id)
    if not note or note.conversation_id != item.id:
        raise NotFound("转交意见")
    if note.status == "delivered":
        raise Conflict("意见已写入固定输入，不能撤回；可在后续执行转交修订意见")
    note.status = "cancelled"
    return note
