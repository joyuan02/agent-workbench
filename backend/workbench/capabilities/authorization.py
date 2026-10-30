"""Agent configuration is the only authority for ordinary capabilities."""

from sqlalchemy import select

from workbench.catalog.models import Agent, AgentVersion
from workbench.errors import DomainError, NotFound

CAPABILITY_AUTHORITY = "agent_config"


def freeze_authority(session, agent_id):
    agent = session.get(Agent, agent_id)
    if agent is None or agent.deleted_at is not None:
        raise NotFound("智能体")
    version = session.scalar(
        select(AgentVersion).where(
            AgentVersion.agent_id == agent_id, AgentVersion.version == agent.revision
        )
    )
    if version is None:
        raise NotFound("智能体当前版本")
    return {
        "authority": CAPABILITY_AUTHORITY,
        "agent_id": agent_id,
        "agent_version_id": version.id,
        "revision": agent.revision,
        "capability_ids": list(dict.fromkeys(version.config.get("capability_ids", []))),
    }


def frozen_authority(snapshot):
    authority = snapshot.get("capability_authorization")
    if authority is not None:
        return authority
    # Old executions keep their original grants and expiry, never current policy grants.
    config = (snapshot.get("permissions") or {}).get("config", {})
    return {
        "authority": "legacy_policy_snapshot",
        "capability_ids": config.get("capability_ids", []),
        "scope": config,
    }


def authorize_capability(session, actor, identity):
    authority = actor.capability_authorization or {}
    if authority.get("authority") not in (CAPABILITY_AUTHORITY, "legacy_policy_snapshot"):
        raise DomainError("capability_forbidden", "本次执行缺少有效的功能权限快照", 403)
    if identity not in authority.get("capability_ids", []):
        raise DomainError(
            "capability_forbidden", "本次执行启动时未启用此功能，请修改智能体后新建执行", 403
        )
    if authority["authority"] == "legacy_policy_snapshot":
        from workbench.permissions.policy import check_context

        check_context(authority.get("scope", {}), actor)
    current = freeze_authority(session, actor.agent_id)
    if identity not in current["capability_ids"]:
        raise DomainError(
            "capability_forbidden", "此功能已从智能体配置中移除，请在智能体页面调整", 403
        )
