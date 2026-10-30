"""Owner catalog actions preserve history and validate the reviewed impact."""

from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion, SkillVersion
from workbench.catalog.schemas import AgentPublish, CatalogDelete, SkillRename
from workbench.catalog.service import describe_skill, publish_agent
from workbench.common import fingerprint, now
from workbench.conversations.models import Conversation, ConversationMember
from workbench.errors import Conflict, NotFound
from workbench.issues.service import lock_graph
from workbench.permissions.models import AgentPolicy
from workbench.permissions.policy import write_audit
from workbench.permissions.schemas import PolicyConfig


def agent_members(session: Session, agent_id: str):
    return session.execute(
        select(ConversationMember, Conversation.kind)
        .join(Conversation, Conversation.id == ConversationMember.conversation_id)
        .join(AgentVersion, AgentVersion.id == ConversationMember.agent_version_id)
        .where(AgentVersion.agent_id == agent_id, ConversationMember.active.is_(True))
        .order_by(ConversationMember.id)
    ).all()


def skill_bindings(session: Session, skill_id: str):
    rows = session.execute(
        select(Agent, AgentVersion)
        .join(AgentVersion, AgentVersion.agent_id == Agent.id)
        .where(Agent.deleted_at.is_(None), AgentVersion.version == Agent.revision)
        .order_by(Agent.id)
    ).all()
    return [(a, v) for a, v in rows if skill_id in v.config["skill_version_ids"]]


def usage(session: Session, kind: str, item_id: str) -> dict:
    item = session.get(Agent if kind == "agents" else SkillVersion, item_id)
    if item is None or item.deleted_at is not None:
        raise NotFound("智能体" if kind == "agents" else "Skill")
    result = {"id": item.id, "name": item.name, "revision": item.revision, "agents": []}
    if kind == "agents":
        members = agent_members(session, item_id)
        result.update(
            workspaces=len({m.conversation_id for m, k in members if k == "workspace"}),
            private_sessions=len({m.conversation_id for m, k in members if k == "private"}),
        )
        refs = [m.id for m, _ in members]
    else:
        bindings = skill_bindings(session, item_id)
        result["agents"] = [
            {"id": a.id, "name": a.name, "revision": a.revision} for a, _ in bindings
        ]
        refs = [(a.id, a.revision) for a, _ in bindings]
    result["impact_hash"] = fingerprint(
        {"kind": kind, "id": item_id, "revision": item.revision, "refs": refs}
    )
    return result


def remove_policy_references(session: Session, *, agent_id=None, skill_id=None):
    for policy in session.scalars(select(AgentPolicy)):
        before = policy.config
        config = deepcopy(before)
        if agent_id == policy.agent_id:
            config = PolicyConfig().model_dump()
        else:
            for rule in config.get("rules", {}).values():
                rule["agent_ids"] = [v for v in rule.get("agent_ids", []) if v != agent_id]
            config["skill_ids"] = [v for v in config.get("skill_ids", []) if v != skill_id]
        if config != before:
            policy.config, policy.revision, policy.updated_at = config, policy.revision + 1, now()
            write_audit(
                session,
                "permissions.catalog_cleanup",
                "移除已删除目录对象的授权引用",
                {
                    "agent_id": policy.agent_id,
                    "removed_agent_id": agent_id,
                    "removed_skill_id": skill_id,
                },
            )


def delete_entry(session: Session, kind: str, item_id: str, data: CatalogDelete) -> dict:
    lock_graph(session)
    item = session.get(Agent if kind == "agents" else SkillVersion, item_id)
    if item is None:
        raise NotFound("智能体" if kind == "agents" else "Skill")
    if item.deleted_at is not None:
        return {"id": item.id, "deleted": True}
    impact = usage(session, kind, item_id)
    if item.revision != data.expected_revision or impact["impact_hash"] != data.impact_hash:
        raise Conflict("对象或关联关系已变化，请重新查看删除影响")
    if kind == "agents":
        conversations = set()
        for member, _ in agent_members(session, item_id):
            member.active = False
            conversations.add(member.conversation_id)
        for conversation_id in conversations:
            session.get(Conversation, conversation_id).revision += 1
        remove_policy_references(session, agent_id=item_id)
    else:
        bindings = skill_bindings(session, item_id)
        if bindings and not data.detach:
            raise Conflict("Skill 正被智能体使用，请确认从关联智能体解绑后删除")
        for agent, version in bindings:
            config = deepcopy(version.config)
            config["skill_version_ids"] = [v for v in config["skill_version_ids"] if v != item_id]
            publish_agent(
                session,
                agent.id,
                AgentPublish(
                    name=agent.name,
                    description=agent.description,
                    config=config,
                    expected_revision=agent.revision,
                ),
            )
            write_audit(
                session,
                "agents.skill_removed",
                "删除 Skill 时发布解绑版本",
                {"agent_id": agent.id, "skill_id": item_id, "revision": agent.revision},
            )
        remove_policy_references(session, skill_id=item_id)
        item.revision += 1
    item.deleted_at = now()
    write_audit(
        session,
        kind + ".delete",
        "用户删除智能体" if kind == "agents" else "用户删除 Skill",
        {"id": item.id, "name": item.name, "impact": impact},
    )
    session.flush()
    return {"id": item.id, "deleted": True}


def rename_skill(session: Session, skill_id: str, data: SkillRename) -> dict:
    lock_graph(session)
    skill = session.get(SkillVersion, skill_id)
    if skill is None or skill.deleted_at is not None:
        raise NotFound("Skill")
    if skill.revision != data.expected_revision:
        raise Conflict("Skill 已变化，请刷新后重试")
    if skill.name != data.name:
        before = skill.name
        skill.name, skill.revision = data.name, skill.revision + 1
        write_audit(
            session,
            "skills.rename",
            "用户修改 Skill 显示名称",
            {"skill_id": skill.id, "before": before, "after": skill.name},
        )
        session.flush()
    return describe_skill(skill)
