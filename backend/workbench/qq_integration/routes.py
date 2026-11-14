from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.catalog.models import Agent, AgentVersion
from workbench.channels.credentials import CredentialVault
from workbench.common import StrictModel, fingerprint, now
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.service import lock_graph
from workbench.permissions.policy import write_audit
from workbench.project_workflows.models import ProjectWorkflow, ProjectWorkflowRun
from workbench.project_workflows.schemas import Key, StaticBinding
from workbench.projects.service import get_project
from workbench.qq_integration.dispatch import publication_context
from workbench.qq_integration.models import (
    QQBot,
    QQDestination,
    QQGrant,
    QQPairing,
    QQPublication,
    QQTarget,
)
from workbench.qq_integration.pairing import confirm_pairing, issue_pairing

router = APIRouter(prefix="/qq", tags=["qq"])
Db = Annotated[Session, Depends(session, scope="function")]
Identifier = Annotated[str, Field(min_length=1, max_length=36)]
AppId = Annotated[str, Field(pattern=r"^[0-9]{1,32}$")]
Label = Annotated[str, Field(min_length=1, max_length=80)]
Alias = Annotated[str, Field(pattern=r"^[\p{Han}A-Za-z0-9_-][\p{Han}A-Za-z0-9_ -]{0,39}$")]


class BotInput(StrictModel):
    app_id: AppId
    label: Label
    mode: Literal["master", "agent"]
    enabled: bool = False
    agent_version_id: Identifier | None = None
    client_secret: SecretStr | None = Field(default=None, min_length=1, max_length=512)


class WorkflowBinding(StrictModel):
    workflow_id: Identifier
    revision: int = Field(ge=1)
    static_bindings: dict[Key, StaticBinding] = Field(default_factory=dict, max_length=40)


class DestinationInput(StrictModel):
    id: Identifier | None = None
    label: Label
    chat_scope: Literal["c2c", "group"]
    project_id: Identifier | None = None
    allow_start: bool = False
    workflow_aliases: dict[Alias, WorkflowBinding] = Field(default_factory=dict, max_length=30)
    active: bool = True


class PairInput(StrictModel):
    app_id: AppId
    grant_access: bool = True
    allow_publish: bool | None = None


class ConfirmInput(StrictModel):
    pending_id: Identifier


class PublicationInput(StrictModel):
    app_id: AppId
    run_id: Identifier
    node_key: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=1000)


def bot_json(row, connector):
    return {
        "app_id": row.app_id,
        "label": row.label,
        "mode": row.mode,
        "enabled": row.enabled,
        "agent_version_id": row.agent_version_id,
        "has_secret": bool(row.encrypted_secret),
        "status": connector.status(row.app_id) if row.enabled else "disabled",
    }


def destination_json(db, row):
    targets = {}
    for target in db.scalars(select(QQTarget).filter_by(destination_id=row.id)):
        targets[target.app_id] = {
            "app_id": target.app_id,
            "status": "paired" if target.active else "missing",
            "active": target.active,
            "allow_publish": target.active and target.allow_publish,
            "grant_count": db.scalar(
                select(func.count()).select_from(QQGrant).filter_by(target_id=target.id)
            ),
        }
    for pair in db.scalars(
        select(QQPairing).where(
            QQPairing.destination_id == row.id,
            QQPairing.proof.is_not(None),
            QQPairing.expires_at > now(),
        )
    ):
        target_status = targets.setdefault(pair.app_id, {"app_id": pair.app_id})
        target_status.update(status="pending", pending_id=pair.id, pending_proof=pair.proof)
    return {
        "id": row.id,
        "label": row.label,
        "chat_scope": row.chat_scope,
        "project_id": row.project_id,
        "allow_start": row.allow_start,
        "workflow_aliases": row.workflow_aliases,
        "active": row.active,
        "targets": list(targets.values()),
    }


def get_destination(db, identity):
    row = db.get(QQDestination, identity)
    if row is None:
        raise NotFound("QQ 接入入口")
    return row


@router.get("/settings")
def get_settings(db: Db, request: Request):
    return {
        "bots": [
            bot_json(row, request.app.state.qq)
            for row in db.scalars(select(QQBot).order_by(QQBot.label, QQBot.app_id))
        ],
        "destinations": [
            destination_json(db, row)
            for row in db.scalars(select(QQDestination).order_by(QQDestination.label))
        ],
    }


@router.post("/bots")
def save_bot(data: BotInput, db: Db, request: Request):
    lock_graph(db)
    if data.mode == "agent" and not data.agent_version_id:
        raise DomainError("qq_agent_required", "请选择专属机器人对应的智能体版本")
    if data.agent_version_id:
        version = db.get(AgentVersion, data.agent_version_id)
        agent = db.get(Agent, version.agent_id) if version else None
        if agent is None or agent.deleted_at is not None:
            raise NotFound("智能体版本")
    bot = db.get(QQBot, data.app_id)
    if bot is None:
        if data.client_secret is None:
            raise DomainError("qq_secret_required", "请输入机器人 ClientSecret")
        bot = QQBot(app_id=data.app_id)
        db.add(bot)
    elif bot.agent_version_id != data.agent_version_id or bot.mode != data.mode:
        if db.scalar(select(QQTarget.id).filter_by(app_id=bot.app_id, active=True).limit(1)):
            raise Conflict("请先解除该机器人在各入口的绑定，再更换机器人身份或智能体版本")
    if data.client_secret is not None:
        value = data.client_secret.get_secret_value().strip()
        if not value:
            raise DomainError("qq_secret_required", "请输入机器人 ClientSecret")
        bot.encrypted_secret = CredentialVault(request.app.state.settings).encrypt(
            f"qq:{data.app_id}", value
        )
    bot.label, bot.mode, bot.enabled = data.label, data.mode, data.enabled
    bot.agent_version_id = data.agent_version_id
    write_audit(db, "qq.bot.configure", "保存 QQ 机器人", {"app_id": bot.app_id})
    return bot_json(bot, request.app.state.qq)


@router.delete("/bots/{app_id}", status_code=204)
def remove_bot(app_id: AppId, db: Db):
    lock_graph(db)
    bot = db.get(QQBot, app_id)
    if bot is None:
        raise NotFound("QQ 机器人")
    db.delete(bot)
    write_audit(db, "qq.bot.remove", "移除 QQ 机器人连接", {"app_id": app_id})


@router.post("/destinations")
def save_destination(data: DestinationInput, db: Db):
    lock_graph(db)
    if data.project_id:
        get_project(db, data.project_id, writable=True)
    if (data.allow_start or data.workflow_aliases) and not data.project_id:
        raise DomainError("qq_project_required", "开放工作流前需先选择项目")
    row = get_destination(db, data.id) if data.id else QQDestination()
    if data.id and (row.project_id != data.project_id or row.chat_scope != data.chat_scope):
        if db.scalar(select(QQTarget.id).filter_by(destination_id=row.id).limit(1)):
            raise Conflict("请先解除机器人绑定，再更换项目或聊天类型")
        db.execute(delete(QQPairing).where(QQPairing.destination_id == row.id))
    existing = row.workflow_aliases or {}
    for alias, binding in data.workflow_aliases.items():
        workflow = db.get(ProjectWorkflow, binding.workflow_id)
        if workflow is None or workflow.project_id != data.project_id:
            raise NotFound("项目工作流")
        if workflow.draft_revision != binding.revision and existing.get(
            alias
        ) != binding.model_dump(mode="json"):
            raise Conflict("工作流版本已变化，请刷新后重新选择")
    for field, value in data.model_dump(mode="json", exclude={"id"}).items():
        setattr(row, field, value)
    db.add(row)
    db.flush()
    write_audit(db, "qq.destination.configure", "保存 QQ 接入入口", {"id": row.id})
    return destination_json(db, row)


@router.delete("/destinations/{identity}", status_code=204)
def remove_destination(identity: Identifier, db: Db):
    lock_graph(db)
    db.delete(get_destination(db, identity))
    write_audit(db, "qq.destination.remove", "移除 QQ 接入入口", {"id": identity})


@router.post("/destinations/{identity}/pair")
def pair_destination(identity: Identifier, data: PairInput, db: Db):
    lock_graph(db)
    return issue_pairing(db, get_destination(db, identity), data)


@router.post("/destinations/{identity}/confirm", status_code=204)
def confirm_destination(identity: Identifier, data: ConfirmInput, db: Db):
    lock_graph(db)
    confirm_pairing(db, get_destination(db, identity), data.pending_id)


@router.delete("/destinations/{identity}/targets/{app_id}", status_code=204)
def remove_target(identity: Identifier, app_id: AppId, db: Db):
    lock_graph(db)
    get_destination(db, identity)
    db.execute(delete(QQPairing).filter_by(destination_id=identity, app_id=app_id))
    db.execute(delete(QQTarget).filter_by(destination_id=identity, app_id=app_id))
    write_audit(db, "qq.target.remove", "解除 QQ 入口绑定", {"id": identity, "app_id": app_id})


def publication_json(row, app_id):
    return {
        "id": row.id,
        "app_id": app_id,
        "run_id": row.run_id,
        "node_key": row.node_key,
        "status": row.status,
        "text": row.text,
    }


@router.get("/destinations/{identity}/publications")
def list_publications(identity: Identifier, db: Db):
    get_destination(db, identity)
    rows = db.execute(
        select(QQPublication, QQTarget.app_id)
        .join(QQTarget, QQTarget.id == QQPublication.target_id)
        .where(QQTarget.destination_id == identity)
        .order_by(QQPublication.created_at.desc())
        .limit(50)
    )
    return {"items": [publication_json(row, app_id) for row, app_id in rows]}


@router.post("/destinations/{identity}/publications", status_code=202)
def queue_publication(identity: Identifier, data: PublicationInput, db: Db):
    lock_graph(db)
    destination = get_destination(db, identity)
    target = db.scalar(select(QQTarget).filter_by(destination_id=identity, app_id=data.app_id))
    bot = db.get(QQBot, data.app_id)
    if (
        not destination.active
        or destination.chat_scope != "group"
        or not destination.project_id
        or not target
        or not target.active
        or not target.allow_publish
        or not bot
        or not bot.enabled
    ):
        raise DomainError("qq_publish_denied", "此机器人未获准向该群主动发布摘要", 403)
    publication_context(
        db,
        project_id=destination.project_id,
        run_id=data.run_id,
        node_key=data.node_key,
        agent_version_id=bot.agent_version_id if bot.mode == "agent" else None,
    )
    run = db.get(ProjectWorkflowRun, data.run_id)
    if not any(
        entry["workflow_id"] == run.project_workflow_id
        for entry in destination.workflow_aliases.values()
    ):
        raise DomainError("qq_publish_denied", "此工作流未授权到该 QQ 入口", 403)
    key = fingerprint([target.id, data.run_id, data.node_key, data.text])
    publication = db.get(QQPublication, key)
    if publication is None:
        publication = QQPublication(
            id=key,
            target_id=target.id,
            run_id=data.run_id,
            node_key=data.node_key,
            text=data.text,
            status="pending",
        )
        db.add(publication)
        write_audit(db, "qq.publication.queue", "提交已审核的 QQ 群摘要", {"id": key})
    return publication_json(publication, target.app_id)
