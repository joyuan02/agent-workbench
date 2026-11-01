"""Owner binding edits publish agent versions; execution snapshots stay immutable."""

from copy import deepcopy
from typing import Literal

from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion, SkillVersion
from workbench.catalog.schemas import AgentPublish
from workbench.catalog.service import publish_agent
from workbench.common import StrictModel, fingerprint
from workbench.errors import Conflict, NotFound
from workbench.issues.service import lock_graph
from workbench.permissions.models import AuditEntry
from workbench.permissions.policy import write_audit
from workbench.skills.requirements import requirements


class BindingChange(StrictModel):
    agent_id: str = Field(min_length=1, max_length=36)
    expected_revision: int = Field(ge=1)
    bound: bool
    same_name_action: Literal["keep", "replace"] | None = None


class BindingUpdate(StrictModel):
    expected_skill_revision: int = Field(ge=1)
    changes: list[BindingChange] = Field(max_length=100)

    @model_validator(mode="after")
    def unique_agents(self):
        if len({c.agent_id for c in self.changes}) != len(self.changes):
            raise ValueError("同一智能体只能提交一次绑定变更")
        return self


def get_skill(db, skill_id):
    skill = db.get(SkillVersion, skill_id)
    if skill is None or skill.deleted_at is not None:
        raise NotFound("Skill")
    return skill


def current_agents(db):
    return db.execute(
        select(Agent, AgentVersion)
        .join(AgentVersion, AgentVersion.agent_id == Agent.id)
        .where(Agent.deleted_at.is_(None), AgentVersion.version == Agent.revision)
        .order_by(Agent.created_at, Agent.id)
    ).all()


def describe_bindings(db: Session, skill_id: str):
    skill = get_skill(db, skill_id)
    required = requirements(skill.import_metadata)["required_capability_ids"]
    same_name = list(
        db.scalars(
            select(SkillVersion).where(
                SkillVersion.name == skill.name,
                SkillVersion.id != skill.id,
                SkillVersion.deleted_at.is_(None),
            )
        )
    )
    return {
        "skill_id": skill.id,
        "skill_revision": skill.revision,
        "agents": [
            {
                "id": agent.id,
                "name": agent.name,
                "description": agent.description,
                "revision": agent.revision,
                "bound": skill.id in version.config["skill_version_ids"],
                "same_name_skills": [
                    {"id": row.id, "package_hash": row.package_hash}
                    for row in same_name
                    if row.id in version.config["skill_version_ids"]
                ],
                "missing_capabilities": [
                    v for v in required if v not in version.config.get("capability_ids", [])
                ],
            }
            for agent, version in current_agents(db)
        ],
    }


def update_bindings(db: Session, skill_id: str, data: BindingUpdate, key: str):
    lock_graph(db)
    operation = fingerprint([skill_id, key])
    digest = fingerprint(data.model_dump())
    previous = db.scalar(
        select(AuditEntry).where(
            AuditEntry.action == "skills.bindings",
            AuditEntry.details["operation"].as_string() == operation,
        )
    )
    if previous:
        if previous.details["digest"] != digest:
            raise Conflict("本次保存标识已被使用，请刷新后重新提交")
        return previous.details["result"]
    skill = get_skill(db, skill_id)
    if skill.revision != data.expected_skill_revision:
        raise Conflict("Skill 已变化，请刷新绑定面板后重试")
    agents = {a.id: (a, v) for a, v in current_agents(db)}
    same_name_ids = set(
        db.scalars(
            select(SkillVersion.id).where(
                SkillVersion.name == skill.name, SkillVersion.id != skill.id
            )
        )
    )
    updates = []
    # Validate every edited agent before publishing any of them.
    for change in data.changes:
        if change.agent_id not in agents:
            raise Conflict("所选智能体已删除，请刷新绑定面板")
        agent, version = agents[change.agent_id]
        if agent.revision != change.expected_revision:
            raise Conflict(f"智能体“{agent.name}”已修改，请刷新后重新选择")
        config = deepcopy(version.config)
        ids = config["skill_version_ids"]
        others = same_name_ids.intersection(ids)
        if change.bound:
            if others and change.same_name_action is None:
                raise Conflict(f"智能体“{agent.name}”已绑定同名其他版本，请选择保留或替换")
            config["skill_version_ids"] = [
                i for i in ids if not (change.same_name_action == "replace" and i in others)
            ]
            if skill.id not in ids:
                config["skill_version_ids"].append(skill.id)
        elif not change.bound:
            config["skill_version_ids"] = [i for i in ids if i != skill.id]
        if config != version.config:
            updates.append((agent, config))
    result = {"changed": len(updates), "agents": []}
    for agent, config in updates:
        updated = publish_agent(
            db,
            agent.id,
            AgentPublish(
                name=agent.name,
                description=agent.description,
                config=config,
                expected_revision=agent.revision,
            ),
        )
        result["agents"].append({"id": agent.id, "revision": updated["revision"]})
    write_audit(
        db,
        "skills.bindings",
        "用户保存 Skill 与智能体的绑定",
        {"skill_id": skill.id, "operation": operation, "digest": digest, "result": result},
    )
    return result
