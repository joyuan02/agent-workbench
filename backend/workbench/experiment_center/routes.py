from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.common import fingerprint, new_id
from workbench.errors import Conflict, DomainError, NotFound
from workbench.experiment_center import service
from workbench.experiment_center.schemas import (
    AdoptRequest,
    CenterCreate,
    LinkRequest,
    TemplateCreate,
    TemplateUpdate,
)
from workbench.experiment_center.templates import (
    BUILTINS,
    describe_template,
    validate_definition,
)
from workbench.issues.service import lock_graph
from workbench.projects.models import ExperimentLink, ExperimentSubmission, SceneTemplate
from workbench.projects.service import get_project

router = APIRouter(tags=["experiment-center"])
Db = Annotated[Session, Depends(session)]


@router.get("/experiment-templates")
def templates(db: Db):
    return [{**t, "builtin": True, "project_id": None} for t in BUILTINS] + [
        describe_template(t)
        for t in db.scalars(select(SceneTemplate).order_by(SceneTemplate.created_at.desc()))
    ]


def checked_definition(data):
    try:
        return validate_definition(data.title, data.kind, data.definition)
    except (ValueError, KeyError, TypeError) as exc:
        message = "模板需包含有效的场景参数、状态、动作和目标"
        if isinstance(exc, ValidationError):
            first = exc.errors()[0]
            message += "：" + ".".join(str(v) for v in first["loc"])
        raise DomainError("template_definition", message, 422) from None


@router.post("/experiment-templates", status_code=201)
def save_template(data: TemplateCreate, db: Db):
    get_project(db, data.project_id, writable=True)
    row = SceneTemplate(
        title=data.title,
        kind=data.kind,
        project_id=data.project_id,
        definition=checked_definition(data),
    )
    db.add(row)
    db.flush()
    return describe_template(row)


@router.patch("/experiment-templates/{identity}")
def edit_template(identity: str, data: TemplateUpdate, db: Db):
    lock_graph(db)
    row = db.get(SceneTemplate, identity)
    if row is None:
        raise NotFound("自定义模板（内置模板请另存副本）")
    if row.revision != data.expected_revision:
        raise Conflict("模板已更新，请刷新")
    get_project(db, data.project_id, writable=True)
    row.title, row.kind, row.project_id = data.title, data.kind, data.project_id
    row.definition = checked_definition(data)
    row.revision += 1
    return describe_template(row)


@router.get("/experiment-center")
def experiments(db: Db, project_id: str | None = None):
    return service.list_records(db, project_id)


@router.post("/experiment-center", status_code=201)
async def create_experiment(
    data: CenterCreate,
    request: Request,
    db: Db,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=120)] = None,
):
    lock_graph(db)
    key = idempotency_key or new_id()
    digest = fingerprint(data.model_dump())
    cached = db.get(ExperimentSubmission, key)
    if cached:
        if cached.digest != digest:
            raise Conflict("同一提交标识不能用于不同实验")
        return service.describe(
            db, cached.kind, service.get_record(db, cached.kind, cached.experiment_id), True
        )
    result = await service.create(db, data, request.app.state.settings, request.app.state.artifacts)
    db.add(
        ExperimentSubmission(
            key=key, digest=digest, kind=result["kind"], experiment_id=result["id"]
        )
    )
    return result


@router.get("/experiment-center/{kind}/{identity}")
def detail(kind: str, identity: str, db: Db):
    return service.describe(db, kind, service.get_record(db, kind, identity), True)


@router.post("/experiment-center/{kind}/{identity}/cancel")
def cancel(kind: str, identity: str, db: Db):
    lock_graph(db)
    return service.cancel(db, kind, identity)


@router.post("/experiment-center/{kind}/{identity}/links")
def link(kind: str, identity: str, data: LinkRequest, db: Db):
    lock_graph(db)
    service.link_task(db, kind, identity, data.conversation_id)
    return {"linked": True}


@router.post("/experiment-center/{kind}/{identity}/adopt")
def adopt(kind: str, identity: str, data: AdoptRequest, request: Request, db: Db):
    lock_graph(db)
    return service.adopt(db, kind, identity, data, request.app.state.artifacts)


@router.get("/conversations/{identity}/experiments")
def task_experiments(identity: str, db: Db):
    from workbench.conversations.registry import get_conversation

    get_conversation(db, identity)
    return [
        service.describe(db, row.kind, service.get_record(db, row.kind, row.experiment_id))
        for row in db.scalars(
            select(ExperimentLink).where(ExperimentLink.conversation_id == identity)
        )
    ]
