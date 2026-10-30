"""Explicit owner adoption and revision restore with source and epoch checks."""

from sqlalchemy import select

from workbench.common import new_id, now
from workbench.conversations.models import Message
from workbench.errors import Conflict, DomainError, NotFound
from workbench.memory import service
from workbench.memory.models import MemoryRevision


def adopt(session, item, data):
    state = service.state_for(session, item)
    if not state:
        raise DomainError("memory_scope", "仅工作区支持任务记忆")
    message = session.get(Message, data.message_id)
    if not message or message.conversation_id != item.id:
        raise NotFound("本任务消息")
    text = data.text or message.content
    if len(text) > 8000:
        raise DomainError("memory_excerpt_required", "消息超过 8000 字符，请选择要采纳的完整段落")
    if data.text and data.text not in message.content:
        raise DomainError("memory_source_mismatch", "采纳文本必须是来源消息的原文片段")
    source = service.index_source(
        session,
        state,
        kind="message",
        source_id=message.id,
        text=message.content,
        title=message.author_name,
        scope="branch" if message.role == "assistant" else "task",
        branch_id=message.step_id,
        metadata={"role": message.role},
    )
    if not source:
        raise DomainError("memory_secret", "消息包含凭据，不能写入记忆索引")
    session.flush()
    document = service.document_for(session, state)
    entries = document.setdefault("entries", [])
    previous = next((e for e in entries if e["id"] == data.supersedes), None)
    if data.supersedes and not previous:
        raise DomainError("memory_supersedes", "被取代条目不属于当前记忆")
    if previous:
        previous["status"] = "superseded"
    if data.scope == "branch" and not message.step_id:
        raise DomainError("memory_scope", "这条消息没有分支标识")
    entries.append(
        {
            "id": new_id(),
            "text": text,
            "kind": data.kind,
            "status": data.status,
            "scope": data.scope,
            "branch_id": message.step_id if data.scope == "branch" else None,
            "sources": [source.id],
            "supersedes": data.supersedes,
            "basis": "用户从消息采纳；原文主张未独立核验",
            "author": "user",
            "accepted_by_user": data.status == "valid",
            "created_at": now(),
            "updated_at": now(),
        }
    )
    service.commit(
        session,
        item,
        document,
        expected_revision=data.expected_revision,
        expected_epoch=data.expected_epoch,
        reason="user_adopt",
        renew=True,
    )
    return service.describe(session, item)


def revision(session, item, number):
    state = service.state_for(session, item)
    row = session.scalar(
        select(MemoryRevision).where(
            MemoryRevision.conversation_id == item.id, MemoryRevision.revision == number
        )
    )
    if not row or not state or row.epoch != state.epoch or not row.document:
        raise NotFound("当前有效期内的记忆版本")
    return {
        "revision": row.revision,
        "epoch": row.epoch,
        "document": row.document,
        "reason": row.reason,
        "created_at": row.created_at,
    }


def restore(session, item, number, data):
    old = revision(session, item, number)
    if old["epoch"] != data.expected_epoch:
        raise Conflict("记忆已清空，不能恢复旧有效期的内容")
    service.commit(
        session,
        item,
        old["document"],
        expected_revision=data.expected_revision,
        expected_epoch=data.expected_epoch,
        reason=f"restore_revision:{number}",
        renew=True,
    )
    return service.describe(session, item)
