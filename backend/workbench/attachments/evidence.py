"""Owner-visible, paged reading observations and exact frozen citation excerpts."""

import base64
import json
import math

from sqlalchemy import and_, or_, select

from workbench.attachments.models import AttachmentEvidence
from workbench.common import fingerprint
from workbench.conversations.models import ConversationExecution, Message
from workbench.errors import DomainError, NotFound
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep, StepAttempt


def message_scope(session, message_id):
    from .service import source_conversation

    message = session.get(Message, message_id)
    if message is None:
        raise NotFound("消息")
    source_conversation(session, message.conversation_id)
    artifact = session.get(Artifact, message.artifact_id) if message.artifact_id else None
    execution = (
        session.scalar(
            select(ConversationExecution).where(
                ConversationExecution.source_message_id == message.id
            )
        )
        if message.role == "user"
        else None
    )
    if message.step_id:
        step = session.get(RunStep, message.step_id)
        run = session.get(IssueRun, step.issue_run_id) if step else None
    else:
        run = (
            session.scalar(
                select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id)
            )
            if execution and execution.workflow_id
            else None
        )
    if run:
        from workbench.resources.scopes import check_sources

        check_sources(session, run)
    return message, artifact, execution, run


def reading_records(session, message_id, *, cursor=None, limit=25):
    message, artifact, execution, run = message_scope(session, message_id)
    refs = execution.inputs.get("attachment_refs", []) if execution else []
    query = (
        select(
            AttachmentEvidence,
            StepAttempt.number,
            StepAttempt.status,
            RunStep.id,
            RunStep.key,
            AgentRun.snapshot,
        )
        .join(StepAttempt, StepAttempt.id == AttachmentEvidence.attempt_id)
        .join(RunStep, RunStep.id == StepAttempt.step_id)
        .join(
            AgentRun,
            and_(AgentRun.issue_run_id == RunStep.issue_run_id, AgentRun.slot == RunStep.slot),
        )
    )
    query = (
        query.where(RunStep.id == message.step_id)
        if message.step_id
        else query.where(RunStep.issue_run_id == run.id)
        if run
        else query.where(False)
    )
    if cursor:
        try:
            if len(cursor) > 400:
                raise ValueError()
            value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if (
                value["message_id"] != message.id
                or type(value["at"]) not in (int, float)
                or not math.isfinite(value["at"])
                or not isinstance(value["id"], str)
            ):
                raise ValueError()
            query = query.where(
                or_(
                    AttachmentEvidence.created_at > value["at"],
                    and_(
                        AttachmentEvidence.created_at == value["at"],
                        AttachmentEvidence.id > value["id"],
                    ),
                )
            )
        except (ValueError, KeyError, TypeError):
            raise DomainError(
                "attachment_evidence_cursor", "阅读记录游标无效或不属于本消息"
            ) from None
    rows = session.execute(
        query.order_by(AttachmentEvidence.created_at, AttachmentEvidence.id).limit(limit + 1)
    ).all()
    items = []
    for observation, number, status, step_id, key, actor in rows[:limit]:
        reference = observation.reference
        items.append(
            {
                "id": observation.id,
                "kind": observation.kind,
                "state": "unknown"
                if observation.state == "prepared" and status != "started"
                else observation.state,
                "source_id": observation.source_id,
                "source": {
                    k: reference.get(k)
                    for k in (
                        "attachment_id",
                        "version_id",
                        "representation_id",
                        "name",
                        "version",
                        "sha256",
                        "representation_sha256",
                        "selector",
                    )
                },
                "step": {
                    "id": step_id,
                    "key": key,
                    "name": actor.get("name", "智能体"),
                    "attempt": number,
                    "attempt_status": status,
                },
                "payload": observation.payload,
                "created_at": observation.created_at,
            }
        )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1][0]
        next_cursor = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {"message_id": message.id, "at": last.created_at, "id": last.id}
                ).encode()
            )
            .decode()
            .rstrip("=")
        )
    return {
        "message_id": message.id,
        "items": items,
        "next_cursor": next_cursor,
        "references": refs,
        "execution_status": run.status if run else execution.status if execution else None,
        "legacy_context_available": bool(
            artifact and artifact.validation.get("attachment_context")
        ),
        "semantic_reading": "not_verified",
        "version": 1,
    }


def citation_detail(session, store, message_id, citation_id):
    from .citations import parse_anchor, resolve_quote

    message, artifact, _, _ = message_scope(session, message_id)
    candidates = artifact.validation.get("attachment_citations", []) if artifact else []
    citation = next(
        (
            c
            for c in candidates
            if c.get("id") == citation_id and c.get("position_verified") is True
        ),
        None,
    )
    if not citation or fingerprint(citation.get("href")) != citation_id:
        raise NotFound("精确来源位置（历史引用可能未记录）")
    try:
        identity, segment, start, end = parse_anchor(citation["href"])
    except (ValueError, TypeError):
        raise DomainError("attachment_citation_integrity", "来源记录格式无效", 409) from None
    if identity != citation["source_id"]:
        raise DomainError("attachment_citation_integrity", "来源记录身份不一致", 409)
    detail = resolve_quote(session, store, citation["reference"], segment, start, end)
    if any(detail[k] != citation[k] for k in ("sha256", "representation_sha256", "quote")):
        raise DomainError("attachment_citation_integrity", "原文与已保存的引用不一致", 409)
    return {
        **detail,
        "id": citation_id,
        "href": citation["href"],
        "source_id": identity,
        "reference": citation["reference"],
        "position_verified": True,
        "semantic_support": "not_verified",
        "message_id": message.id,
    }


def merged_length(ranges, length):
    position, total = 0, 0
    for start, end in sorted(ranges):
        start, end = max(0, start), min(length, end)
        if end > max(position, start):
            total += end - max(position, start)
        position = max(position, end)
    return total


def step_coverage(session, store, message_id, record_id, *, offset=0, limit=50):
    from .service import checked_selector, matches, read_frozen, resolve_representation

    message, _, _, run = message_scope(session, message_id)
    record = session.get(AttachmentEvidence, record_id)
    attempt = session.get(StepAttempt, record.attempt_id) if record else None
    step = session.get(RunStep, attempt.step_id) if attempt else None
    if not step or (
        step.id != message.step_id if message.step_id else not run or step.issue_run_id != run.id
    ):
        raise NotFound("本消息的阅读记录")
    reference = record.reference
    read_frozen(session, store, reference, max_chars=1)
    _, _, representation, data = resolve_representation(
        session,
        reference["attachment_id"],
        reference["version_id"],
        reference["representation_id"],
        store,
    )
    selected = [
        s for s in data["segments"] if matches(s, checked_selector(reference.get("selector")))
    ]
    observations = list(
        session.scalars(
            select(AttachmentEvidence)
            .join(StepAttempt, StepAttempt.id == AttachmentEvidence.attempt_id)
            .where(StepAttempt.step_id == step.id, AttachmentEvidence.source_id == record.source_id)
        )
    )
    submitted, read, images = {}, {}, set()
    for observation in observations:
        payload = observation.payload
        categories = (
            [(read, payload.get("segments", []))]
            if observation.kind == "read"
            else [
                (submitted, payload.get("loaded_segments", []) + payload.get("read_segments", []))
            ]
            if observation.state == "sent"
            else []
        )
        for bucket, spans in categories:
            for span in spans:
                if type(span.get("start")) is int and type(span.get("end")) is int:
                    bucket.setdefault(span["id"], []).append((span["start"], span["end"]))
        if observation.kind == "input" and observation.state == "sent":
            images.update(a.get("asset_id") for a in payload.get("images", []))
    items, totals = (
        [],
        {
            "segments": len(selected),
            "characters": 0,
            "submitted_characters": 0,
            "tool_read_characters": 0,
            "not_confirmed_submitted_characters": 0,
        },
    )
    for index, segment in enumerate(selected):
        size = len(segment.get("text", ""))
        sent, fetched = (
            merged_length(submitted.get(segment["id"], []), size),
            merged_length(read.get(segment["id"], []), size),
        )
        totals["characters"] += size
        totals["submitted_characters"] += sent
        totals["tool_read_characters"] += fetched
        totals["not_confirmed_submitted_characters"] += size - sent
        if offset <= index < offset + limit:
            items.append(
                {
                    "id": segment["id"],
                    "locator": segment.get("locator", {}),
                    "kind": segment["kind"],
                    "characters": size,
                    "submitted_characters": sent,
                    "tool_read_characters": fetched,
                    "not_confirmed_submitted_characters": size - sent,
                    "image_submitted": bool(images.intersection(segment.get("asset_ids", []))),
                }
            )
    return {
        "message_id": message.id,
        "record_id": record.id,
        "step_id": step.id,
        "totals": totals,
        "items": items,
        "next_offset": offset + limit if offset + limit < len(selected) else None,
        "parser_status": representation.status,
        "parser_complete": data.get("complete") is True,
        "warnings": data.get("warnings", []),
        "semantic_reading": "not_verified",
    }
