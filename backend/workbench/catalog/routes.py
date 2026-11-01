from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.catalog import lifecycle, service
from workbench.catalog.bindings import (
    BindingUpdate,
    current_agents,
    describe_bindings,
    update_bindings,
)
from workbench.catalog.models import AgentVersion, SkillVersion
from workbench.catalog.schemas import (
    CatalogDelete,
    SkillCreate,
    SkillRename,
)
from workbench.errors import NotFound
from workbench.permissions.owner_configuration import (
    OwnerAgentCreate,
    OwnerAgentPublish,
)
from workbench.permissions.policy import write_audit

router = APIRouter(tags=["catalog"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.get("/agents")
def list_agents(db: SessionDep):
    return service.list_agents(db)


@router.post("/agents", status_code=201)
def create_agent(data: OwnerAgentCreate, db: SessionDep):
    result = service.create_agent(db, data)
    write_audit(
        db,
        "agents.create",
        "用户创建智能体",
        {"agent_id": result["id"], "version": result["revision"]},
    )
    return result


@router.post("/agents/{agent_id}/versions", status_code=201)
def publish_agent(agent_id: str, data: OwnerAgentPublish, db: SessionDep):
    result = service.publish_agent(db, agent_id, data)
    write_audit(
        db,
        "agents.publish",
        "用户发布智能体新版本",
        {
            "agent_id": agent_id,
            "before_revision": data.expected_revision,
            "after_revision": result["revision"],
        },
    )
    return result


@router.get("/agent-versions/{version_id}")
def get_agent_version(version_id: str, db: SessionDep):
    version = db.get(AgentVersion, version_id)
    if version is None:
        raise NotFound("智能体版本")
    return {
        "id": version.id,
        "agent_id": version.agent_id,
        "version": version.version,
        "config": version.config,
    }


@router.get("/skills")
def list_skills(db: SessionDep):
    from collections import Counter

    counts = Counter(i for _, v in current_agents(db) for i in set(v.config["skill_version_ids"]))
    return [
        {**service.describe_skill(skill), "binding_count": counts[skill.id]}
        for skill in db.scalars(
            select(SkillVersion)
            .where(SkillVersion.deleted_at.is_(None))
            .order_by(SkillVersion.created_at)
        )
    ]


@router.get("/skills/{skill_id}/bindings")
def skill_bindings(skill_id: str, db: SessionDep):
    return describe_bindings(db, skill_id)


@router.put("/skills/{skill_id}/bindings")
def save_skill_bindings(
    skill_id: str,
    data: BindingUpdate,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=120)],
):
    return update_bindings(db, skill_id, data, idempotency_key)


@router.post("/skills", status_code=201)
def create_skill(data: SkillCreate, db: SessionDep):
    return service.create_skill(db, data)


@router.get("/agents/{agent_id}/usage")
def agent_usage(agent_id: str, db: SessionDep):
    return lifecycle.usage(db, "agents", agent_id)


@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: str, data: CatalogDelete, db: SessionDep):
    return lifecycle.delete_entry(db, "agents", agent_id, data)


@router.get("/skills/{skill_id}/usage")
def skill_usage(skill_id: str, db: SessionDep):
    return lifecycle.usage(db, "skills", skill_id)


@router.delete("/skills/{skill_id}")
def delete_skill(skill_id: str, data: CatalogDelete, db: SessionDep):
    return lifecycle.delete_entry(db, "skills", skill_id, data)


@router.patch("/skills/{skill_id}")
def rename_skill(skill_id: str, data: SkillRename, db: SessionDep):
    return lifecycle.rename_skill(db, skill_id, data)


@router.get("/agents/{agent_id}/history")
def agent_history(
    agent_id: str,
    db: SessionDep,
    task: str = "",
    status: Literal["running", "succeeded", "failed", "paused", "cancelled", "queued", "blocked"]
    | None = None,
    after: float | None = Query(default=None, ge=0),
    until: float | None = Query(default=None, ge=0),
    cursor: str | None = Query(default=None, max_length=300),
    limit: int = Query(default=30, ge=1, le=50),
):
    from workbench.runtime.history import list_history

    return list_history(
        db, agent_id, task=task, status=status, after=after, until=until, cursor=cursor, limit=limit
    )


@router.get("/agents/{agent_id}/history/{step_id}")
def agent_history_detail(agent_id: str, step_id: str, db: SessionDep):
    from workbench.runtime.history import history_detail

    return history_detail(db, agent_id, step_id)
