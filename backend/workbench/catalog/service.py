from sqlalchemy import select, update
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion, SkillVersion
from workbench.catalog.schemas import AgentCreate, AgentPublish, SkillCreate
from workbench.channels.service import get_channel
from workbench.common import fingerprint
from workbench.errors import Conflict, NotFound
from workbench.skills.service import file_manifest


def check_skills(session: Session, ids: list[str]) -> list[SkillVersion]:
    skills = [session.get(SkillVersion, value) for value in ids]
    if any(skill is None or skill.deleted_at is not None for skill in skills):
        raise NotFound("所选 Skill 版本")
    return skills


def describe_agent(session: Session, agent: Agent) -> dict:
    version = session.scalar(
        select(AgentVersion).where(
            AgentVersion.agent_id == agent.id, AgentVersion.version == agent.revision
        )
    )
    return {
        "id": agent.id,
        "name": agent.name,
        "description": agent.description,
        "revision": agent.revision,
        "version_id": version.id,
        "config": version.config,
        "created_at": agent.created_at,
    }


def latest_version(session: Session, version_id: str) -> AgentVersion:
    """Membership follows the library; submitted execution snapshots stay immutable."""
    original = session.get(AgentVersion, version_id)
    if original is None:
        raise NotFound("智能体版本")
    agent = session.get(Agent, original.agent_id)
    return session.scalar(
        select(AgentVersion).where(
            AgentVersion.agent_id == agent.id, AgentVersion.version == agent.revision
        )
    )


def list_agents(session: Session) -> list[dict]:
    return [
        describe_agent(session, agent)
        for agent in session.scalars(
            select(Agent).where(Agent.deleted_at.is_(None)).order_by(Agent.created_at)
        )
    ]


def check_model_budget(session, model):
    import workbench.runtime.providers  # noqa: F401 -- install built-in drivers
    from workbench.framework.drivers import drivers

    driver = drivers.get(model.provider, model.driver_version)
    driver.options.model_validate(model.driver_options)
    if model.channel_id:
        from workbench.channels.profiles import freeze_effective
        from workbench.channels.service import current_version

        channel = get_channel(session, model.channel_id)
        raw = current_version(session, channel).config
        freeze_effective(raw, model.model or raw["default_model"], model.max_output_tokens)


def check_capabilities(config):
    from workbench.capabilities.service import check_ids

    check_ids(config.capability_ids)


def create_agent(session: Session, data: AgentCreate) -> dict:
    from workbench.issues.service import lock_graph

    lock_graph(session)
    check_skills(session, data.config.skill_version_ids)
    check_capabilities(data.config)
    check_model_budget(session, data.config.model)
    agent = Agent(name=data.name, description=data.description)
    session.add(agent)
    session.flush()
    session.add(AgentVersion(agent_id=agent.id, version=1, config=data.config.model_dump()))
    session.flush()
    return describe_agent(session, agent)


def publish_agent(session: Session, agent_id: str, data: AgentPublish) -> dict:
    from workbench.issues.service import lock_graph

    lock_graph(session)
    check_skills(session, data.config.skill_version_ids)
    check_capabilities(data.config)
    check_model_budget(session, data.config.model)
    agent = session.get(Agent, agent_id)
    if agent is None or agent.deleted_at is not None:
        raise NotFound("智能体")
    changed = session.execute(
        update(Agent)
        .where(Agent.id == agent_id, Agent.revision == data.expected_revision)
        .values(name=data.name, description=data.description, revision=data.expected_revision + 1)
    )
    if changed.rowcount != 1:
        raise Conflict("智能体已被修改，请刷新后重试")
    session.add(
        AgentVersion(
            agent_id=agent_id, version=data.expected_revision + 1, config=data.config.model_dump()
        )
    )
    session.flush()
    session.refresh(agent)
    return describe_agent(session, agent)


def create_skill(session: Session, data: SkillCreate) -> dict:
    from workbench.issues.service import lock_graph

    lock_graph(session)
    skill = SkillVersion(**data.model_dump(), content_hash=fingerprint(data.content))
    session.add(skill)
    session.flush()
    return describe_skill(skill)


def describe_skill(skill: SkillVersion) -> dict:
    from workbench.skills.requirements import requirements

    return {
        "dependencies": requirements(skill.import_metadata),
        "id": skill.id,
        "revision": skill.revision,
        "name": skill.name,
        "description": skill.description,
        "content": skill.content,
        "content_hash": skill.content_hash,
        "package_hash": skill.package_hash,
        "source": skill.source,
        "metadata": skill.import_metadata,
        "files": file_manifest(skill),
        "created_at": skill.created_at,
    }
