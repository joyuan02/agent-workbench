"""Small durable observations, separate from model understanding and full requests."""

from copy import deepcopy

from sqlalchemy import select

from workbench.attachments.models import AttachmentEvidence
from workbench.common import fingerprint
from workbench.errors import DomainError


def spans(segments):
    return [
        {k: segment[k] for k in ("id", "locator", "start", "end", "complete") if k in segment}
        for segment in segments
    ]


def add(session, attempt_id, kind, source, payload, call_key=""):
    existing = session.scalar(
        select(AttachmentEvidence).where(
            AttachmentEvidence.attempt_id == attempt_id,
            AttachmentEvidence.kind == kind,
            AttachmentEvidence.call_key == call_key,
            AttachmentEvidence.source_id == source["id"],
        )
    )
    reference = source["frozen_ref"]
    if existing:
        if fingerprint(existing.reference) != fingerprint(reference) or fingerprint(
            existing.payload
        ) != fingerprint(payload):
            raise DomainError("attachment_evidence_conflict", "冻结读取记录与原回执不一致")
        return existing
    row = AttachmentEvidence(
        attempt_id=attempt_id,
        kind=kind,
        call_key=call_key,
        source_id=source["id"],
        reference=deepcopy(reference),
        payload=deepcopy(payload),
        state="read" if kind == "read" else "prepared",
    )
    session.add(row)
    return row


def record_inputs(session, attempt, request):
    manifest = request.get("context_manifest") or {}
    loaded = {s["source_id"]: s for s in manifest.get("loaded", {}).get("attachments", [])}
    for identity, source in request.get("context_sources", {}).items():
        if source.get("kind") != "attachment":
            continue
        initial = loaded.get(identity, {})
        add(
            session,
            attempt.id,
            "input",
            source,
            {
                "loaded_segments": spans(initial.get("segments", [])),
                "read_segments": [
                    span
                    for r in manifest.get("reads", {}).get(identity, [])
                    for span in spans(r.get("segments", []))
                ],
                "parser_status": source.get("parser_status", "unknown"),
                "parser_complete": source.get("parser_complete"),
                "coverage": source.get("coverage", {}),
                "warnings": source.get("warnings", []),
                "total_segments": source.get("total_segments"),
                "pagination_complete": source.get("pagination_complete"),
                "images": [],
            },
        )


def record_read(session, attempt, call, request, result):
    source = request.get("context_sources", {}).get(result.get("source_id"))
    if not source or source.get("kind") != "attachment":
        return
    add(
        session,
        attempt.id,
        "read",
        source,
        {
            "segments": spans(result.get("segments", [])),
            "next_cursor": result.get("next_cursor"),
            "parser_status": result.get("parser_status", "unknown"),
            "selector": call.get("arguments", {}).get("selector"),
        },
        call["id"],
    )


def observe_input(session, attempt_id, *, state=None, media=None):
    for row in session.scalars(
        select(AttachmentEvidence).where(
            AttachmentEvidence.attempt_id == attempt_id, AttachmentEvidence.kind == "input"
        )
    ):
        if state and row.state != "sent":
            row.state = state
        if media is not None:
            row.payload = {
                **row.payload,
                "images": [deepcopy(m) for m in media if m.get("source_id") == row.source_id],
            }


def record_search(session, attempt, call, request, result):
    for scope in result.get("scopes", []):
        source = request.get("context_sources", {}).get(scope["source_id"])
        if source and source.get("kind") == "attachment":
            row = add(
                session,
                attempt.id,
                "search",
                source,
                {
                    "matches": sum(
                        h["source_id"] == source["id"] for h in result.get("results", [])
                    ),
                    "index_complete": scope["index_complete"],
                    "parser_complete": scope["parser_complete"],
                    "warnings": scope["warnings"],
                },
                call["id"],
            )
            row.state = "searched"
