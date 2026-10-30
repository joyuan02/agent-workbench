from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.errors import NotFound
from workbench.permissions.models import AuditEntry, ToolOperation
from workbench.permissions.operations import decide, describe_operation
from workbench.permissions.owner_configuration import (
    OwnerPolicyUpdate,
    describe_policy,
    save_owner_policy,
)
from workbench.permissions.schemas import ACTIONS, Decision

router = APIRouter(prefix="/permissions", tags=["permissions"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.get("/actions")
def actions():
    return [{"id": action, "name": name} for action, name in ACTIONS.items()]


@router.get("/agents/{agent_id}")
def policy(agent_id: str, db: SessionDep):
    return describe_policy(db, agent_id)


@router.put("/agents/{agent_id}")
def update_policy(agent_id: str, data: OwnerPolicyUpdate, db: SessionDep):
    return save_owner_policy(db, agent_id, data)


@router.get("/operations")
def operations(db: SessionDep, pending: bool = False, conversation_id: str | None = None):
    query = select(ToolOperation)
    if pending:
        query = query.where(ToolOperation.status == "pending")
    if conversation_id:
        query = query.where(ToolOperation.conversation_id == conversation_id)
    rows = db.scalars(query.order_by(ToolOperation.created_at.desc()).limit(100))
    return [describe_operation(db, row, details=row.status == "pending") for row in rows]


@router.get("/operations/{operation_id}")
def operation_detail(operation_id: str, db: SessionDep):
    operation = db.get(ToolOperation, operation_id)
    if operation is None:
        raise NotFound("工具操作")
    return describe_operation(db, operation)


@router.post("/operations/{operation_id}/decision")
def decision(operation_id: str, data: Decision, db: SessionDep):
    return decide(db, operation_id, data.decision, data.expected_digest)


@router.get("/audit")
def audit(db: SessionDep):
    return [
        {
            "id": row.id,
            "actor_type": row.actor_type,
            "actor_id": row.actor_id,
            "action": row.action,
            "summary": row.summary,
            "details": row.details,
            "created_at": row.created_at,
        }
        for row in db.scalars(select(AuditEntry).order_by(AuditEntry.created_at.desc()).limit(200))
    ]


@router.get("/tasks")
def tasks(db: SessionDep):
    rows = db.execute(
        select(ConversationExecution, Conversation.title)
        .join(Conversation, Conversation.id == ConversationExecution.conversation_id)
        .order_by(ConversationExecution.created_at.desc())
        .limit(100)
    ).all()
    return [
        {"id": row.id, "title": title, "created_at": row.created_at, "status": row.status}
        for row, title in rows
    ]
