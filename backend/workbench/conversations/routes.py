from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.conversations.independent_reviews import router as independent_review_router
from workbench.conversations.models import Conversation, ConversationExecution, Material
from workbench.conversations.registry import (
    add_member,
    create_conversation,
    describe_member,
    get_conversation,
    update_conversation,
    update_member,
)
from workbench.conversations.schemas import (
    ConversationCreate,
    ConversationUpdate,
    ExecutionAction,
    MaterialCreate,
    MemberCreate,
    MemberUpdate,
    StageUpdate,
    TaskDelete,
    TaskRequest,
    TaskRestore,
)
from workbench.conversations.service import preview_plan, submit_message
from workbench.conversations.views import (
    conversation_detail,
    describe_conversation,
    describe_execution,
    describe_material,
    list_messages,
)
from workbench.errors import Conflict, NotFound

router = APIRouter(tags=["conversations"])
router.include_router(independent_review_router)
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.get("/conversations")
def conversations(
    db: SessionDep,
    kind: Literal["workspace", "private"] = "workspace",
    archived: bool = False,
    deleted: bool = False,
):
    from workbench.issues.models import Issue

    return [
        describe_conversation(db, c)
        for c in db.scalars(
            select(Conversation)
            .outerjoin(Issue, Issue.id == Conversation.issue_id)
            .where(
                Conversation.kind == kind,
                Issue.deleted_at.is_not(None) if deleted else Issue.deleted_at.is_(None),
            )
            .where(True if deleted else Conversation.archived == archived)
            .order_by(Conversation.created_at.desc())
        )
    ]


@router.post("/conversations", status_code=201)
def create(data: ConversationCreate, db: SessionDep):
    return describe_conversation(db, create_conversation(db, data))


@router.get("/conversations/{conversation_id}")
def detail(conversation_id: str, db: SessionDep):
    return conversation_detail(db, get_conversation(db, conversation_id))


@router.patch("/conversations/{conversation_id}")
def edit(conversation_id: str, data: ConversationUpdate, db: SessionDep):
    item = get_conversation(db, conversation_id)
    update_conversation(db, item, data)
    return describe_conversation(db, item)


@router.post("/conversations/{conversation_id}/stage")
def stage(
    conversation_id: str,
    data: StageUpdate,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    from workbench.conversations.stages import change_stage

    item = change_stage(
        db,
        get_conversation(db, conversation_id),
        data,
        idempotency_key,
        request.app.state.settings,
        request.app.state.artifacts,
    )
    return describe_conversation(db, item)


@router.post("/conversations/{conversation_id}/members", status_code=201)
def member(conversation_id: str, data: MemberCreate, db: SessionDep):
    return describe_member(db, add_member(db, get_conversation(db, conversation_id), data))


@router.patch("/conversations/{conversation_id}/members/{member_id}")
def member_edit(conversation_id: str, member_id: str, data: MemberUpdate, db: SessionDep):
    return describe_member(
        db, update_member(db, get_conversation(db, conversation_id), member_id, data)
    )


@router.post("/conversations/{conversation_id}/plan")
def plan(conversation_id: str, data: TaskRequest, db: SessionDep):
    return preview_plan(db, get_conversation(db, conversation_id), data)


@router.post("/conversations/{conversation_id}/messages", status_code=202)
def send(
    conversation_id: str,
    data: TaskRequest,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    execution = submit_message(
        db,
        get_conversation(db, conversation_id),
        data,
        idempotency_key,
        request.app.state.settings,
        request.app.state.artifacts,
    )
    return describe_execution(db, execution)


@router.get("/conversations/{conversation_id}/messages")
def messages(conversation_id: str, db: SessionDep, before: str | None = None):
    get_conversation(db, conversation_id)
    return list_messages(db, conversation_id, before)


@router.post("/conversation-executions/{execution_id}/actions")
def action(
    execution_id: str,
    data: ExecutionAction,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=120)] = None,
):
    from workbench.common import new_id
    from workbench.conversations.recovery import execute_action
    from workbench.issues.service import lock_graph

    lock_graph(db)
    execution = db.get(ConversationExecution, execution_id)
    if execution is None:
        raise NotFound("消息执行")
    item = get_conversation(db, execution.conversation_id)
    result = execute_action(
        db,
        item,
        execution,
        data,
        idempotency_key or new_id(),
        request.app.state.settings,
        request.app.state.artifacts,
    )
    return describe_execution(db, result)


@router.post("/conversations/{conversation_id}/materials", status_code=201)
def attach(conversation_id: str, data: MaterialCreate, request: Request, db: SessionDep):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    item = get_conversation(db, conversation_id)
    from workbench.issues.identity import assert_available

    assert_available(db, item)
    if item.archived:
        raise Conflict("请先恢复已归档的会话")
    digest, key = request.app.state.artifacts.write(data.content)
    material = Material(
        conversation_id=conversation_id, name=data.name, content_hash=digest, storage_key=key
    )
    db.add(material)
    db.flush()
    return describe_material(material)


@router.get("/materials/{material_id}/download")
def download(material_id: str, request: Request, db: SessionDep):
    item = db.get(Material, material_id)
    if item is None:
        raise NotFound("材料")
    name = quote(item.name, safe="")
    return Response(
        content=request.app.state.artifacts.read(item),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=material.txt; filename*=UTF-8''{name}"
        },
    )


@router.get("/conversations/{conversation_id}/deletion-preview")
def deletion_preview_route(conversation_id: str, db: SessionDep):
    from workbench.conversations.lifecycle import deletion_preview

    return deletion_preview(db, get_conversation(db, conversation_id))


@router.delete("/conversations/{conversation_id}")
def delete_task_route(
    conversation_id: str,
    data: "TaskDelete",
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    from workbench.conversations.lifecycle import delete_task

    return delete_task(db, get_conversation(db, conversation_id), data, idempotency_key)


@router.post("/conversations/{conversation_id}/restore")
def restore_task_route(
    conversation_id: str,
    data: "TaskRestore",
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    from workbench.conversations.lifecycle import restore_task

    return describe_conversation(
        db, restore_task(db, get_conversation(db, conversation_id), data, idempotency_key)
    )


@router.get("/conversations/{conversation_id}/updates")
def updates_route(conversation_id: str, db: SessionDep, cursor: str | None = None):
    from workbench.conversations.updates import updates

    return updates(db, get_conversation(db, conversation_id), cursor)


@router.get("/conversations/{conversation_id}/artifacts")
def task_artifacts(conversation_id: str, db: SessionDep, current: bool = True):
    from workbench.runtime.delivery_publication import describe_delivery
    from workbench.runtime.models import Artifact, IssueRun

    item = get_conversation(db, conversation_id)
    rows = db.execute(
        select(Artifact, ConversationExecution)
        .join(IssueRun, IssueRun.id == Artifact.issue_run_id)
        .outerjoin(
            ConversationExecution, ConversationExecution.workflow_id == IssueRun.workflow_run_id
        )
        .where(
            IssueRun.conversation_id == conversation_id,
            Artifact.is_current.is_(True) if current else True,
        )
        .order_by(Artifact.created_at.desc())
    ).all()
    return [
        {
            **describe_delivery(db, a, None),
            "producer_step_id": a.producer_step_id,
            "execution_id": execution.id if execution else None,
            "cycle_id": execution.plan.get("cycle_id") if execution else None,
            "current_round": bool(
                execution
                and execution.plan.get("cycle_id") == item.active_cycle_id
                and not execution.plan.get("superseded_by")
            ),
        }
        for a, execution in rows
    ]
