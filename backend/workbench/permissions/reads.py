from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, SkillVersion
from workbench.catalog.service import describe_agent
from workbench.channels.models import Channel
from workbench.errors import DomainError, NotFound
from workbench.permissions.policy import (
    Actor,
    authorize,
    channel_allowed,
    skill_allowed,
    visible_agent,
)
from workbench.skills.packages import decode_text
from workbench.skills.service import file_manifest


def execute_read(session: Session, actor: Actor, name: str, data: dict) -> dict:
    if name == "workbench_list_agents":
        authorize(session, actor, "agents.read")
        rows = [
            a
            for a in session.scalars(
                select(Agent).where(Agent.deleted_at.is_(None)).order_by(Agent.created_at)
            )
            if visible_agent(session, actor, a.id)
        ]
        return {
            "agents": [
                {"id": a.id, "name": a.name, "description": a.description, "revision": a.revision}
                for a in rows[:100]
            ],
            "has_more": len(rows) > 100,
        }
    if name == "workbench_get_agent":
        authorize(session, actor, "agents.read", data["agent_id"])
        agent = session.get(Agent, data["agent_id"])
        if agent is None:
            raise NotFound("智能体")
        return describe_agent(session, agent)
    if name == "workbench_list_runtimes":
        authorize(session, actor, "agents.model")
        channels = []
        for channel in session.scalars(select(Channel).where(Channel.enabled.is_(True))):
            try:
                channel_allowed(session, actor, {"provider": "channel", "channel_id": channel.id})
                channels.append({"id": channel.id, "name": channel.name})
            except DomainError:
                continue
        return {"runtimes": channels}
    authorize(session, actor, "skills.read")
    if name == "workbench_list_skills":
        rows = []
        for skill in session.scalars(
            select(SkillVersion)
            .where(SkillVersion.deleted_at.is_(None))
            .order_by(SkillVersion.created_at)
        ):
            try:
                skill_allowed(session, actor, skill.id)
            except DomainError:
                continue
            from workbench.assurance.service import skill_profile

            profile = (
                skill_profile(session, skill) if len(rows) < 100 else {"revision": 0, "data": {}}
            )
            rows.append(
                {
                    "id": skill.id,
                    "name": skill.name,
                    "description": skill.description[:300],
                    "routing_profile_revision": profile["revision"],
                    "routing_summary": {
                        key: profile["data"].get(key, "")[:200]
                        for key in ("purpose", "use_when", "avoid_when")
                    },
                    "summary_only": True,
                }
            )
        return {"skills": rows[:100], "has_more": len(rows) > 100}
    skill_allowed(session, actor, data["skill_id"])
    skill = session.get(SkillVersion, data["skill_id"])
    if skill is None:
        raise NotFound("Skill")
    if name == "workbench_get_skill":
        from workbench.assurance.service import skill_profile

        return {
            "routing_profile": skill_profile(session, skill),
            "id": skill.id,
            "name": skill.name,
            "description": skill.description,
            "content": skill.content[:20000],
            "truncated": len(skill.content) > 20000,
            "metadata": skill.import_metadata,
            "files": file_manifest(skill),
        }
    if name == "workbench_read_skill_file":
        file = next((f for f in skill.files if f.path == data["path"]), None)
        if file is None:
            raise NotFound("包内文件")
        text = decode_text(file.data)
        if text is None:
            raise DomainError("binary_file", "该文件不是 UTF-8 文本，不能通过此工具解析")
        start, end = data["offset"], data["offset"] + data["length"]
        return {
            "path": file.path,
            "content": text[start:end],
            "next_offset": end if end < len(text) else None,
            "total_characters": len(text),
        }
    raise DomainError("unknown_tool", "没有此平台工具")
