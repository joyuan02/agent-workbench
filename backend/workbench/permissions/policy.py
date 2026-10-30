"""Authorization uses backend actor identity and both frozen and live policy."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion, SkillVersion
from workbench.channels.models import Channel
from workbench.common import now
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.service import lock_graph
from workbench.permissions.models import AgentCreation, AgentPolicy, AuditEntry
from workbench.permissions.schemas import READ_ACTIONS, PolicyConfig, PolicyUpdate
from workbench.runtime.models import AgentRun, IssueRun, RunStep


@dataclass(frozen=True)
class Actor:
    agent_id: str
    run_id: str
    conversation_id: str | None
    execution_id: str | None
    policy: dict
    capability_authorization: dict | None = None


def denied(message="当前授权不允许此操作"):
    return DomainError("permission_denied", message, 403)


def snapshot_policy(session: Session, agent_id: str) -> dict:
    agent = session.get(Agent, agent_id)
    policy = session.get(AgentPolicy, agent_id) if agent and agent.deleted_at is None else None
    return {
        "revision": policy.revision if policy else 0,
        "config": {k: v for k, v in policy.config.items() if k != "capability_ids"}
        if policy
        else PolicyConfig().model_dump(),
    }


def bind_policy(session: Session, agent_id: str, execution_id: str | None) -> dict:
    policy = session.get(AgentPolicy, agent_id)
    if execution_id and policy and policy.config.get("execution_id") == "next":
        policy.config = {**policy.config, "execution_id": execution_id}
        policy.revision += 1
        policy.updated_at = now()
        session.flush()
        write_audit(
            session,
            "permissions.bound",
            "一次授权已绑定本次任务",
            {"agent_id": agent_id, "execution_id": execution_id},
        )
    return snapshot_policy(session, agent_id)


def actor_for(session: Session, run: IssueRun, step: RunStep) -> Actor:
    record = session.scalar(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
    )
    from workbench.capabilities.authorization import frozen_authority
    from workbench.capabilities.service import selected_snapshot

    snapshot = selected_snapshot(run, step, record)
    agent_id = session.get(AgentVersion, record.agent_version_id).agent_id
    return Actor(
        agent_id,
        run.id,
        run.conversation_id,
        run.manifest.get("execution_id"),
        record.snapshot.get("permissions", {"revision": 0, "config": PolicyConfig().model_dump()}),
        frozen_authority(snapshot),
    )


def configs(session: Session, actor: Actor) -> list[dict]:
    return [actor.policy["config"], snapshot_policy(session, actor.agent_id)["config"]]


def check_context(config: dict, actor: Actor):
    if config.get("expires_at") is not None and config["expires_at"] <= now():
        raise denied("授权已过期")
    if config.get("conversation_ids") and actor.conversation_id not in config["conversation_ids"]:
        raise denied("此工作区或私聊不在授权范围内")
    if config.get("execution_id") and actor.execution_id != config["execution_id"]:
        raise denied("授权仅限指定任务")


def is_protected(session: Session, agent_id: str) -> bool:
    policy = session.get(AgentPolicy, agent_id)
    if not policy:
        return False
    return policy.config.get("protected", False) or any(
        action not in READ_ACTIONS and rule["mode"] != "deny"
        for action, rule in policy.config.get("rules", {}).items()
    )


def authorize(
    session: Session,
    actor: Actor,
    action: str,
    target: str | None = None,
    *,
    new_target: bool = False,
) -> str:
    if target is not None:
        target_agent = session.get(Agent, target)
        if target_agent is None or target_agent.deleted_at is not None:
            raise denied("目标智能体已删除或不可用")
    modes = []
    for config in configs(session, actor):
        check_context(config, actor)
        rule = config.get("rules", {}).get(action, {})
        mode = rule.get("mode", "deny")
        if mode == "deny":
            raise denied()
        if (
            new_target
            and action != "agents.create"
            and rule.get("scope", "selected") not in {"created", "all"}
        ):
            raise denied("新建角色的 Skill 或模型配置需授权‘自己创建的智能体’或‘全部智能体’范围")
        if target is not None:
            if action not in READ_ACTIONS:
                if target == actor.agent_id:
                    raise denied("智能体不能修改自己的行为配置")
                if is_protected(session, target) and not rule.get("allow_protected", False):
                    raise denied("目标具有管理权限或已受保护，需单独授权")
            scope = rule.get("scope", "selected")
            creation = session.get(AgentCreation, target) if scope == "created" else None
            allowed = (
                scope == "all"
                or (scope == "selected" and target in rule.get("agent_ids", []))
                or (creation is not None and creation.creator_agent_id == actor.agent_id)
            )
            if not allowed:
                raise denied("目标智能体不在授权范围内")
        modes.append(mode)
    return "ask" if "ask" in modes else "allow"


def skill_allowed(session: Session, actor: Actor, skill_id: str):
    skill = session.get(SkillVersion, skill_id)
    if skill is None or skill.deleted_at is not None:
        raise denied("Skill 已删除或不可用")
    for config in configs(session, actor):
        check_context(config, actor)
        if config.get("skill_scope") != "all" and skill_id not in config.get("skill_ids", []):
            raise denied("Skill 不在授权范围内")


def channel_allowed(session: Session, actor: Actor, model: dict):
    if model["provider"] == "demo":
        return
    if model["provider"] != "channel":
        raise denied("管理工具只能选用已授权的模型通道或演示模型")
    for config in configs(session, actor):
        check_context(config, actor)
        if model["channel_id"] not in config.get("channel_ids", []):
            raise denied("模型通道不在授权范围内")


def visible_agent(session: Session, actor: Actor, agent_id: str) -> bool:
    try:
        return authorize(session, actor, "agents.read", agent_id) == "allow"
    except DomainError:
        return False


def write_audit(session: Session, action: str, summary: str, details: dict, *, actor_id=None):
    session.add(
        AuditEntry(
            actor_type="agent" if actor_id else "owner",
            actor_id=actor_id,
            action=action,
            summary=summary,
            details=details,
        )
    )


def save_policy(session: Session, agent_id: str, data: PolicyUpdate) -> dict:
    lock_graph(session)
    agent = session.get(Agent, agent_id)
    if agent is None or agent.deleted_at is not None:
        raise NotFound("智能体")
    previous = snapshot_policy(session, agent_id)
    if previous["revision"] != data.expected_revision:
        raise Conflict("权限已变化，请刷新后重新设置")
    config = data.config.model_dump()
    for rule in data.config.rules.values():
        if any(
            (a := session.get(Agent, value)) is None or a.deleted_at is not None
            for value in rule.agent_ids
        ):
            raise NotFound("授权目标智能体")
    if any(
        (s := session.get(SkillVersion, value)) is None or s.deleted_at is not None
        for value in config["skill_ids"]
    ):
        raise NotFound("授权 Skill")
    if any(session.get(Channel, value) is None for value in config["channel_ids"]):
        raise NotFound("授权模型通道")
    if any(session.get(Conversation, value) is None for value in config["conversation_ids"]):
        raise NotFound("授权会话")
    if (
        config["execution_id"] not in (None, "next")
        and session.get(ConversationExecution, config["execution_id"]) is None
    ):
        raise NotFound("授权任务")
    record = session.get(AgentPolicy, agent_id)
    if record is None:
        record = AgentPolicy(agent_id=agent_id, config=config)
        session.add(record)
    else:
        record.config, record.revision, record.updated_at = config, record.revision + 1, now()
    session.flush()
    write_audit(
        session,
        "permissions.update",
        "更新智能体权限",
        {"agent_id": agent_id, "before": previous, "after": snapshot_policy(session, agent_id)},
    )
    return {"agent_id": agent_id, **snapshot_policy(session, agent_id)}
