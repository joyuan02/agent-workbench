from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.conversations.registry import get_conversation
from workbench.errors import Conflict, DomainError
from workbench.issues.identity import assert_available
from workbench.issues.service import lock_graph
from workbench.memory import service
from workbench.memory.schemas import MemoryAdopt, MemoryCommand, MemoryEdit, MemoryPatch

router = APIRouter(tags=["task-memory"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


def item_for(db, conversation_id):
    item = get_conversation(db, conversation_id)
    assert_available(db, item)
    return item


@router.get("/conversations/{conversation_id}/memory")
def detail(conversation_id: str, db: SessionDep):
    return service.describe(db, item_for(db, conversation_id))


@router.put("/conversations/{conversation_id}/memory")
def edit(conversation_id: str, data: MemoryEdit, db: SessionDep):
    from workbench.memory.edits import apply_edit

    return apply_edit(db, item_for(db, conversation_id), data)


@router.post("/conversations/{conversation_id}/memory/{action}")
def command(
    conversation_id: str, action: str, data: MemoryCommand, request: Request, db: SessionDep
):
    lock_graph(db)
    item = item_for(db, conversation_id)
    state = service.state_for(db, item)
    if not state or (state.revision, state.epoch) != (data.expected_revision, data.expected_epoch):
        raise Conflict("记忆版本已变化，请刷新")
    if action == "forget":
        service.expire(db, state, force=True)
    elif action == "rebuild":
        service.rebuild(db, item, request.app.state.artifacts)
    else:
        raise DomainError("memory_action", "不支持的记忆操作")
    return service.describe(db, item)


@router.patch("/conversations/{conversation_id}/memory")
def patch_memory(conversation_id: str, data: MemoryPatch, db: SessionDep):
    from workbench.memory.edits import apply_edit
    from workbench.memory.schemas import MemoryEntry

    lock_graph(db)
    item = item_for(db, conversation_id)
    state = service.state_for(db, item)
    if not state:
        raise DomainError("memory_scope", "仅工作区任务支持记忆")
    current = {e["id"]: e for e in service.document_for(db, state).get("entries", [])}
    if len({e.id for e in data.upserts}) != len(data.upserts) or {e.id for e in data.upserts} & set(
        data.delete_ids
    ):
        raise DomainError("memory_patch", "增量中存在重复或冲突的条目操作")
    if set(data.delete_ids) - current.keys():
        raise DomainError("memory_patch", "待删除条目不属于当前记忆")
    for identity in data.delete_ids:
        del current[identity]
    current.update({e.id: e.model_dump() for e in data.upserts})
    fields = MemoryEntry.model_fields.keys()
    return apply_edit(
        db,
        item,
        MemoryEdit(
            expected_revision=data.expected_revision,
            expected_epoch=data.expected_epoch,
            entries=[
                MemoryEntry.model_validate({k: v for k, v in e.items() if k in fields})
                for e in current.values()
            ],
        ),
        changed_ids={e.id for e in data.upserts},
    )


@router.get("/conversations/{conversation_id}/memory/sources")
def sources(conversation_id: str, db: SessionDep, q: str = ""):
    if len(q) > 200:
        raise DomainError("memory_query", "检索词过长")
    return service.search(db, item_for(db, conversation_id), q, owner=True)


@router.get("/conversations/{conversation_id}/memory/sources/{source_id}")
def source(conversation_id: str, source_id: str, db: SessionDep):
    return service.read_source(db, item_for(db, conversation_id), source_id, owner=True)


@router.post("/conversations/{conversation_id}/memory/entries/adopt")
def adopt(conversation_id: str, data: MemoryAdopt, db: SessionDep):
    from workbench.memory.actions import adopt as apply

    lock_graph(db)
    return apply(db, item_for(db, conversation_id), data)


@router.get("/conversations/{conversation_id}/memory/revisions/{number}")
def revision(conversation_id: str, number: int, db: SessionDep):
    from workbench.memory.actions import revision as read

    return read(db, item_for(db, conversation_id), number)


@router.post("/conversations/{conversation_id}/memory/revisions/{number}/restore")
def restore(conversation_id: str, number: int, data: MemoryCommand, db: SessionDep):
    from workbench.memory.actions import restore as apply

    lock_graph(db)
    return apply(db, item_for(db, conversation_id), number, data)
