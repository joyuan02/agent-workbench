"""Deterministic memory lifecycle. Never promotes model claims into accepted facts."""

import re
from copy import deepcopy

from sqlalchemy import delete, or_, select, update

from workbench.common import fingerprint, now
from workbench.conversations.models import Conversation, Message
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.identity import assert_available, deleted_task
from workbench.memory.models import MemoryRevision, MemorySource, TaskMemory
from workbench.policies import MAX_MEMORY_ENTRIES
from workbench.runtime.models import Artifact, IssueRun

TTL = 7 * 24 * 3600


def state_for(session, item):
    if item.kind != "workspace":
        return None
    state = session.scalar(
        select(TaskMemory).where(TaskMemory.conversation_id == item.id).with_for_update()
    )
    if state is None:
        state = TaskMemory(conversation_id=item.id)
        session.add(state)
        session.flush()
    expire(session, state)
    return state


def expire(session, state, *, force=False):
    if not force and state.expires_at > now():
        return False
    # A paused task may expire; only actual in-flight calls protect their epoch.
    active = session.scalar(
        select(IssueRun.id)
        .where(
            IssueRun.conversation_id == state.conversation_id,
            IssueRun.status.in_(("running", "pause_requested", "cancel_requested")),
            IssueRun.lease_expires_at > now(),
        )
        .limit(1)
    )
    if active and not force:
        return False
    state.epoch += 1
    state.history_floor = now()
    state.expires_at = now() + TTL
    state.revision += 1
    session.execute(
        delete(MemorySource).where(MemorySource.conversation_id == state.conversation_id)
    )
    # Clear derived historical memory too. Frozen execution inputs are independent.
    session.execute(
        update(MemoryRevision)
        .where(MemoryRevision.conversation_id == state.conversation_id)
        .values(document={})
    )
    session.add(
        MemoryRevision(
            conversation_id=state.conversation_id,
            revision=state.revision,
            epoch=state.epoch,
            document={"entries": [], "artifacts": []},
            reason="forgotten" if force else "expired",
        )
    )
    session.flush()
    return True


def touch(session, item):
    state = state_for(session, item)
    if state:
        state.last_activity_at = now()
        state.expires_at = now() + TTL
    return state


def document_for(session, state):
    row = session.scalar(
        select(MemoryRevision).where(
            MemoryRevision.conversation_id == state.conversation_id,
            MemoryRevision.revision == state.revision,
        )
    )
    return deepcopy(row.document) if row else {"entries": [], "artifacts": []}


def freeze_memory(session, item):
    state = state_for(session, item)
    if state is None:
        return None
    document = document_for(session, state)
    selected = {
        identity
        for entry in document.get("entries", [])
        if entry.get("status") not in ("rejected", "superseded")
        for identity in entry.get("sources", [])
    }
    task_selected = {
        identity
        for entry in document.get("entries", [])
        if entry.get("scope", "task") == "task"
        and entry.get("status") not in ("rejected", "superseded")
        for identity in entry.get("sources", [])
    }
    source_rows = (
        list(
            session.scalars(
                select(MemorySource).where(
                    MemorySource.conversation_id == item.id,
                    MemorySource.epoch == state.epoch,
                    MemorySource.id.in_(selected),
                )
            )
        )
        if selected
        else []
    )
    sources = [
        {
            "id": "memory:" + r.id,
            "kind": r.kind,
            "name": r.title,
            "hash": r.source_hash,
            "content": r.text,
            "scope": "task" if r.id in task_selected else r.scope,
            "branch_id": r.branch_id,
        }
        for r in source_rows
    ]
    return {
        "sources": sources,
        "conversation_id": item.id,
        "epoch": state.epoch,
        "revision": state.revision,
        "document": document,
        "checksum": fingerprint(document),
        "history_floor": state.history_floor,
        "expires_at": state.expires_at,
        "authority": "data-only",
    }


def commit(session, item, document, *, expected_revision, expected_epoch, reason, renew=False):
    assert_available(session, item)
    state = state_for(session, item)
    if state is None:
        raise DomainError("memory_scope", "任务记忆仅适用于工作区任务")
    if len(document.get("entries", [])) > MAX_MEMORY_ENTRIES:
        raise DomainError("memory_entry_limit", "手工记忆条目最多 64 条；自动要求单独保存")
    if state.revision != expected_revision or state.epoch != expected_epoch:
        raise Conflict("记忆版本或有效期已变化，请刷新后重新整理")
    state.revision += 1
    session.add(
        MemoryRevision(
            conversation_id=item.id,
            revision=state.revision,
            epoch=state.epoch,
            document=deepcopy(document),
            reason=reason,
        )
    )
    if renew:
        touch(session, item)
    session.flush()
    return state


def describe(session, item):
    state = state_for(session, item)
    if state is None:
        raise DomainError("memory_scope", "私聊使用独立会话，不共享任务记忆")
    revisions = list(
        session.scalars(
            select(MemoryRevision)
            .where(MemoryRevision.conversation_id == item.id)
            .order_by(MemoryRevision.revision.desc())
            .limit(20)
        )
    )
    return {
        "epoch": state.epoch,
        "revision": state.revision,
        "last_activity_at": state.last_activity_at,
        "expires_at": state.expires_at,
        "history_floor": state.history_floor,
        "document": document_for(session, state),
        "revisions": [
            {
                "revision": r.revision,
                "reason": r.reason,
                "created_at": r.created_at,
                "cleared": not bool(r.document),
            }
            for r in revisions
        ],
        "source_count": len(
            list(
                session.scalars(
                    select(MemorySource.id).where(MemorySource.conversation_id == item.id)
                )
            )
        ),
        "strategy": "verbatim-source-index",
        "consolidation_calls": 0,
    }


def index_source(
    session, state, *, kind, source_id, text, title, scope="task", branch_id=None, metadata=None
):
    if re.search(
        r"(?:sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api[_ -]?key|password|密码)\s*[:=]\s*\S+)",
        text,
        re.I,
    ):
        return None
    row = session.scalar(
        select(MemorySource).where(
            MemorySource.conversation_id == state.conversation_id,
            MemorySource.epoch == state.epoch,
            MemorySource.kind == kind,
            MemorySource.source_id == source_id,
        )
    )
    if row is None:
        row = MemorySource(
            conversation_id=state.conversation_id,
            epoch=state.epoch,
            kind=kind,
            source_id=source_id,
            source_hash=fingerprint(text),
            text=text,
            title=title,
            scope=scope,
            branch_id=branch_id,
            metadata_json=metadata or {},
        )
        session.add(row)
    return row


def record_finish(session, run):
    if not run.conversation_id:
        return
    item = session.get(Conversation, run.conversation_id)
    if item.kind != "workspace" or deleted_task(session, item):
        return
    state = state_for(session, item)
    frozen = run.manifest.get("inputs", {}).get("memory")
    # A delayed result must never recreate memory after forget/expiry.
    if frozen and frozen["epoch"] != state.epoch:
        return
    document = document_for(session, state)
    pointers = {p["id"]: p for p in document.get("artifacts", [])}
    for artifact in session.scalars(
        select(Artifact).where(Artifact.issue_run_id == run.id, Artifact.is_current.is_(True))
    ):
        message = session.scalar(select(Message).where(Message.artifact_id == artifact.id))
        if message:
            index_source(
                session,
                state,
                kind="artifact",
                source_id=artifact.id,
                text=message.content,
                title=artifact.title,
                scope="branch",
                branch_id=artifact.producer_step_id,
                metadata={
                    "version": artifact.version,
                    "kind": "agent_opinion",
                    "status": "unverified",
                },
            )
        pointers[artifact.id] = {
            "id": artifact.id,
            "version": artifact.version,
            "hash": artifact.content_hash,
            "title": artifact.title,
            "kind": "agent_opinion",
            "status": "unverified",
            "run_id": run.id,
            "step_id": artifact.producer_step_id,
            "scope": "branch",
            "created_at": artifact.created_at,
        }
    document["artifacts"] = list(pointers.values())[-100:]
    commit(
        session,
        item,
        document,
        expected_revision=state.revision,
        expected_epoch=state.epoch,
        reason="run_finished",
    )
    # This records genuine execution completion, not background housekeeping activity.
    state.last_activity_at = now()
    state.expires_at = now() + TTL


def rebuild(session, item, store):
    """Explicit owner action: indexes original history without inventing a summary."""
    state = touch(session, item)
    if state is None:
        raise DomainError("memory_scope", "仅工作区任务支持记忆整理")
    for message in session.scalars(select(Message).where(Message.conversation_id == item.id)):
        index_source(
            session,
            state,
            kind="message",
            source_id=message.id,
            text=message.content,
            title=message.author_name,
            scope="branch" if message.role == "assistant" else "task",
            branch_id=message.step_id,
            metadata={
                "role": message.role,
                "created_at": message.created_at,
                "kind": "agent_opinion" if message.role == "assistant" else "user_given",
            },
        )
    document = document_for(session, state)
    commit(
        session,
        item,
        document,
        expected_revision=state.revision,
        expected_epoch=state.epoch,
        reason="manual_source_rebuild",
    )


def search(session, item, query, *, branch_id=None, owner=False):
    state = state_for(session, item)
    if state is None:
        return []
    rows = session.scalars(
        select(MemorySource)
        .where(
            MemorySource.conversation_id == item.id,
            MemorySource.epoch == state.epoch,
            MemorySource.text.contains(query, autoescape=True),
            True
            if owner
            else or_(MemorySource.scope == "task", MemorySource.branch_id == branch_id)
            if branch_id
            else MemorySource.scope == "task",
        )
        .order_by(MemorySource.created_at.desc())
        .limit(100)
    )
    return [
        {
            "id": r.id,
            "kind": r.kind,
            "source_id": r.source_id,
            "hash": r.source_hash,
            "title": r.title,
            "scope": r.scope,
            "branch_id": r.branch_id,
            "metadata": r.metadata_json,
        }
        for r in rows
        if owner or r.scope == "task" or r.branch_id == branch_id
    ][:20]


def read_source(session, item, identity, *, branch_id=None, owner=False):
    state = state_for(session, item)
    row = session.get(MemorySource, identity)
    if (
        not row
        or not state
        or row.conversation_id != item.id
        or row.epoch != state.epoch
        or not (owner or row.scope == "task" or row.branch_id == branch_id)
    ):
        raise NotFound("本任务可见的记忆来源")
    return {
        "id": row.id,
        "text": row.text,
        "hash": row.source_hash,
        "source_id": row.source_id,
        "kind": row.kind,
        "scope": row.scope,
        "metadata": row.metadata_json,
    }


def cleanup(session):
    for state in session.scalars(select(TaskMemory).where(TaskMemory.expires_at <= now())):
        expire(session, state)


def capture_requirements(session, item, message):
    state = state_for(session, item)
    if state is None:
        return
    from uuid import NAMESPACE_URL, uuid5

    text = item.description or item.title
    identity = str(uuid5(NAMESPACE_URL, item.id + ":description:" + str(item.revision)))
    source = index_source(
        session,
        state,
        kind="task_description",
        source_id=identity,
        text=text,
        title="任务描述",
        metadata={"conversation_revision": item.revision, "kind": "user_given"},
    )
    index_source(
        session,
        state,
        kind="message",
        source_id=message.id,
        text=message.content,
        title="本轮用户要求",
        metadata={"kind": "user_given", "created_at": message.created_at},
    )
    session.flush()
    document = document_for(session, state)
    # Automatic requirements have a separate ledger; they cannot consume the 64
    # owner-managed evidence/decision slots or silently evict one of those entries.
    requirements = document.setdefault("requirements", [])
    requirements[:] = [r for r in requirements if r.get("kind") != "task_description"]
    if source:
        requirements.insert(
            0,
            {
                "id": source.id,
                "kind": "task_description",
                "text": text,
                "sources": [source.id],
                "revision": item.revision,
            },
        )
    # Backfill only user inputs in this still-live epoch. The history floor
    # prevents reconstruction of forgotten task history.
    for prior in session.scalars(
        select(Message)
        .where(
            Message.conversation_id == item.id,
            Message.role == "user",
            Message.created_at >= state.history_floor,
        )
        .order_by(Message.created_at, Message.id)
    ):
        row = index_source(
            session,
            state,
            kind="message",
            source_id=prior.id,
            text=prior.content,
            title="用户要求",
            metadata={"kind": "user_given", "created_at": prior.created_at},
        )
        session.flush()
        if row and not any(r.get("id") == row.id for r in requirements):
            requirements.append(
                {
                    "id": row.id,
                    "kind": "user_message",
                    "text": prior.content,
                    "sources": [row.id],
                    "created_at": prior.created_at,
                    "authority": "user-input-not-verified-fact",
                }
            )
    commit(
        session,
        item,
        document,
        expected_revision=state.revision,
        expected_epoch=state.epoch,
        reason="requirements_snapshot",
    )
