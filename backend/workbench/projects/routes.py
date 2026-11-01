from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.common import StrictModel, now
from workbench.conversations.registry import get_conversation
from workbench.errors import Conflict
from workbench.projects.models import Project
from workbench.projects.service import (
    assign_project,
    describe_project,
    get_project,
    move_preview,
    navigation,
    search_tasks,
)

router = APIRouter(tags=["projects"])
Db = Annotated[Session, Depends(session)]


class ProjectCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    background: str = Field(default="", max_length=10000)


class ProjectUpdate(ProjectCreate):
    expected_revision: int = Field(ge=1)
    archived: bool = False


class ProjectMove(StrictModel):
    project_id: str | None = None
    expected_project_id: str | None = None
    include_children: bool = False


class BulkMove(ProjectMove):
    conversation_ids: list[str] = Field(min_length=1, max_length=100)
    expected_projects: dict[str, str | None] = Field(default_factory=dict)
    expected_preview_hash: str | None = Field(default=None, min_length=64, max_length=64)


@router.post("/project-task-moves/preview")
def preview_move(data: BulkMove, db: Db):
    return move_preview(
        db, data.conversation_ids, data.project_id, data.expected_projects, data.include_children
    )


@router.post("/project-task-moves")
def bulk_move(data: BulkMove, db: Db):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    preview = move_preview(
        db, data.conversation_ids, data.project_id, data.expected_projects, data.include_children
    )
    if data.expected_preview_hash and data.expected_preview_hash != preview["hash"]:
        raise Conflict("任务关系或目标项目已变化，请刷新移动预览后确认")
    items = [get_conversation(db, identity) for identity in dict.fromkeys(data.conversation_ids)]
    count = 0
    for item in items:
        if (
            item.id not in data.expected_projects
            or item.project_id != data.expected_projects[item.id]
        ):
            raise Conflict("所选任务的归属已改变，请刷新")
    for item in items:
        chain = navigation(db, item)["ancestors"]
        if any(a["id"] in data.conversation_ids for a in chain):
            continue
        count += assign_project(
            db,
            item,
            data.project_id,
            expected_project_id=data.expected_projects[item.id],
            include_children=data.include_children,
        )["moved"]
    return {"moved": count, "project_id": data.project_id}


@router.get("/projects")
def projects(db: Db):
    return [
        describe_project(db, p)
        for p in db.scalars(select(Project).order_by(Project.updated_at.desc()))
    ]


@router.post("/projects", status_code=201)
def create(data: ProjectCreate, db: Db):
    row = Project(**data.model_dump())
    db.add(row)
    db.flush()
    return describe_project(db, row)


@router.patch("/projects/{identity}")
def update(identity: str, data: ProjectUpdate, db: Db):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    row = get_project(db, identity)
    if row.revision != data.expected_revision:
        raise Conflict("项目已变化，请刷新后重试")
    row.title, row.background, row.archived = data.title, data.background, data.archived
    row.revision += 1
    row.updated_at = now()
    return describe_project(db, row)


@router.get("/task-search")
def search(
    db: Db,
    project_id: str | None = None,
    q: str = Query(default="", max_length=200),
    archived: bool = False,
    deleted: bool = False,
    stage: str | None = None,
    owner: str | None = None,
    execution_status: str | None = None,
    sort: Literal["created", "activity"] = "created",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=60, ge=1, le=100),
):
    return search_tasks(
        db,
        project_id=project_id,
        query=q,
        archived=archived,
        deleted=deleted,
        stage=stage,
        owner=owner,
        execution_status=execution_status,
        sort=sort,
        offset=offset,
        limit=limit,
    )


@router.get("/conversations/{identity}/navigation")
def task_navigation(identity: str, db: Db):
    return navigation(db, get_conversation(db, identity))


@router.post("/conversations/{identity}/project")
def move(identity: str, data: ProjectMove, db: Db):
    return assign_project(db, get_conversation(db, identity), **data.model_dump())
