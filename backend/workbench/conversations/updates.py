"""Resumable incremental public drafts with metadata change detection."""

import base64
import json

from sqlalchemy import func, select

from workbench.common import fingerprint
from workbench.conversations.models import Material, Message
from workbench.conversations.views import conversation_detail
from workbench.runtime.models import IssueRun, RunEvent
from workbench.runtime.streaming import describe_streams


def updates(session, item, cursor=None):
    previous = {}
    if cursor and len(cursor) < 30000:
        try:
            previous = json.loads(base64.urlsafe_b64decode(cursor).decode())
        except (ValueError, TypeError, UnicodeError):
            pass
    if not isinstance(previous, dict):
        previous = {}
    # The event sequence changes on publication, retries, approvals and stage actions.
    # State/revision identifiers cover owner edits without copying message bodies.
    from workbench.catalog.models import Agent
    from workbench.channels.models import Channel
    from workbench.permissions.models import ToolOperation

    signatures = {
        "revision": item.revision,
        "stage": item.stage,
        "active": item.active_task_execution_id,
        "event": session.scalar(select(func.max(RunEvent.id))),
        "messages": session.scalar(
            select(func.count()).select_from(Message).where(Message.conversation_id == item.id)
        ),
        "materials": session.scalar(
            select(func.count()).select_from(Material).where(Material.conversation_id == item.id)
        ),
        "roles": [
            tuple(r) for r in session.execute(select(Agent.id, Agent.revision, Agent.deleted_at))
        ],
        "channels": [
            tuple(r) for r in session.execute(select(Channel.id, Channel.revision, Channel.enabled))
        ],
        "operations": [
            tuple(r)
            for r in session.execute(
                select(ToolOperation.id, ToolOperation.status).where(
                    ToolOperation.conversation_id == item.id
                )
            )
        ],
    }
    streams = describe_streams(session, item.id)
    signatures["runs"] = [
        tuple(r)
        for r in session.execute(
            select(IssueRun.id, IssueRun.status, IssueRun.used_calls, IssueRun.finish_reason).where(
                IssueRun.conversation_id == item.id
            )
        )
    ]
    signatures["draft_states"] = [(d["attempt_id"], d["state"]) for d in streams]
    from workbench.conversations.models import ConversationMember
    from workbench.runtime.delivery_models import ReviewNote

    signatures["notes"] = [
        tuple(r)
        for r in session.execute(
            select(ReviewNote.id, ReviewNote.status, ReviewNote.delivered_at).where(
                ReviewNote.conversation_id == item.id
            )
        )
    ]
    signatures["members"] = [
        tuple(r)
        for r in session.execute(
            select(
                ConversationMember.id,
                ConversationMember.agent_version_id,
                ConversationMember.alias,
                ConversationMember.instructions,
                ConversationMember.channel_id,
                ConversationMember.active,
            ).where(ConversationMember.conversation_id == item.id)
        )
    ]
    meta = fingerprint(signatures)
    changed = meta != previous.get("meta")
    patches = []
    positions = {}
    for draft in streams:
        identity = draft["attempt_id"]
        old = previous.get("drafts", {}).get(identity, {})
        position = old.get("length", 0)
        valid = (
            type(position) is int
            and 0 <= position <= len(draft["content"])
            and old.get("prefix") == fingerprint(draft["content"][:position])
        )
        if old.get("sequence") != draft["sequence"] or not valid:
            patches.append(
                {
                    **draft,
                    "content": draft["content"][position:] if valid else draft["content"],
                    "mode": "append" if valid else "replace",
                    "offset": position if valid else 0,
                    "offset_utf16": len(draft["content"][:position].encode("utf-16-le")) // 2
                    if valid
                    else 0,
                }
            )
        positions[identity] = {
            "sequence": draft["sequence"],
            "length": len(draft["content"]),
            "prefix": fingerprint(draft["content"]),
        }
    next_cursor = base64.urlsafe_b64encode(
        json.dumps({"meta": meta, "drafts": positions}, separators=(",", ":")).encode()
    ).decode()
    return {
        "cursor": next_cursor,
        "metadata_changed": changed,
        "snapshot": conversation_detail(session, item, streams=False) if changed else None,
        "drafts": patches,
        "draft_ids": list(positions),
    }
