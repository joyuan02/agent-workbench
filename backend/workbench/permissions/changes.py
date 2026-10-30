"""Immutable, field-scoped change plans reuse the catalog's versioned writes."""

from copy import deepcopy

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.schemas import AgentCreate, AgentPublish
from workbench.catalog.service import create_agent, describe_agent, publish_agent
from workbench.conversations.models import Conversation, ConversationMember
from workbench.errors import Conflict, NotFound
from workbench.permissions.models import AgentCreation
from workbench.permissions.policy import Actor, authorize, channel_allowed, skill_allowed
from workbench.permissions.tools import ChangeBatch


def impacts(session: Session, agent_id: str) -> dict:
    counts = dict(
        session.execute(
            select(Conversation.kind, func.count(func.distinct(Conversation.id)))
            .join(ConversationMember, ConversationMember.conversation_id == Conversation.id)
            .join(AgentVersion, AgentVersion.id == ConversationMember.agent_version_id)
            .where(AgentVersion.agent_id == agent_id, ConversationMember.active.is_(True))
            .group_by(Conversation.kind)
        ).all()
    )
    return {"workspaces": counts.get("workspace", 0), "private_sessions": counts.get("private", 0)}


def compile_changes(session: Session, actor: Actor, batch: ChangeBatch) -> tuple[dict, str]:
    plans = []
    modes = []
    for change in batch.changes:
        target = change.agent_id
        before = None
        if change.kind == "create":
            actions = ["agents.create"]
            after = AgentCreate(
                name=change.name, config={"instructions": change.instructions}
            ).model_dump()
        else:
            # Check permission before fetching or returning target configuration.
            candidate_actions = []
            if any(
                getattr(change, key) is not None
                for key in ("name", "description", "instructions", "sop")
            ):
                candidate_actions.append("agents.update")
            if change.skill_version_ids is not None:
                candidate_actions.append("agents.bind_skills")
            if change.model is not None:
                candidate_actions.append("agents.model")
            for action in [*candidate_actions, "agents.publish"]:
                modes.append(
                    authorize(session, actor, action, target, new_target=change.kind == "create")
                )
            agent = session.get(Agent, target)
            if agent is None:
                raise NotFound("目标智能体")
            if agent.revision != change.expected_revision:
                raise Conflict("目标智能体已更新，请重新读取最新版本")
            current = describe_agent(session, agent)
            before = {key: current[key] for key in ("name", "description", "config")}
            after = deepcopy(before)
            actions = [*candidate_actions, "agents.publish"]
        for key in ("name", "description"):
            if getattr(change, key) is not None:
                after[key] = getattr(change, key)
        for key in ("instructions", "sop", "skill_version_ids", "model"):
            value = getattr(change, key)
            if value is not None:
                after["config"][key] = value.model_dump() if key == "model" else value
        if change.skill_version_ids is not None:
            if "agents.bind_skills" not in actions:
                actions.append("agents.bind_skills")
            old_ids = set(before["config"]["skill_version_ids"]) if before else set()
            for value in set(change.skill_version_ids) - old_ids:
                skill_allowed(session, actor, value)
        if change.model is not None:
            if "agents.model" not in actions:
                actions.append("agents.model")
            channel_allowed(session, actor, after["config"]["model"])
        for action in actions:
            modes.append(
                authorize(session, actor, action, target, new_target=change.kind == "create")
            )
        checked = AgentCreate.model_validate(after)
        from workbench.catalog.service import check_skills
        from workbench.channels.service import get_channel

        check_skills(session, checked.config.skill_version_ids)
        if checked.config.model.channel_id:
            channel = get_channel(session, checked.config.model.channel_id)
            if not channel.enabled:
                raise Conflict("所选模型通道已停用")
        plans.append(
            {
                "kind": change.kind,
                "agent_id": target,
                "base_revision": change.expected_revision,
                "before": before,
                "after": checked.model_dump(),
                "actions": actions,
                "impact": impacts(session, target)
                if target
                else {"workspaces": 0, "private_sessions": 0},
            }
        )
    return {"reason": batch.reason, "changes": plans}, "ask" if "ask" in modes else "allow"


def recheck_plan(session: Session, actor: Actor, plan: dict) -> str:
    modes = []
    for change in plan["changes"]:
        target = change["agent_id"]
        for action in change["actions"]:
            modes.append(
                authorize(session, actor, action, target, new_target=change["kind"] == "create")
            )
        if target:
            agent = session.get(Agent, target)
            if agent is None or agent.revision != change["base_revision"]:
                raise Conflict("确认前目标版本已变化，请重新生成变更")
        old = set(change["before"]["config"]["skill_version_ids"]) if change["before"] else set()
        for value in set(change["after"]["config"]["skill_version_ids"]) - old:
            skill_allowed(session, actor, value)
        if "agents.model" in change["actions"]:
            channel_allowed(session, actor, change["after"]["config"]["model"])
            from workbench.channels.service import get_channel

            model = change["after"]["config"]["model"]
            if (
                model["provider"] == "channel"
                and not get_channel(session, model["channel_id"]).enabled
            ):
                raise Conflict("所选模型通道已停用")
    return "ask" if "ask" in modes else "allow"


def apply_plan(session: Session, actor: Actor, plan: dict) -> dict:
    # Validate every target before changing any of them; caller holds the graph lock.
    recheck_plan(session, actor, plan)
    results = []
    for change in plan["changes"]:
        if change["kind"] == "create":
            value = create_agent(session, AgentCreate.model_validate(change["after"]))
            session.add(
                AgentCreation(
                    agent_id=value["id"], creator_agent_id=actor.agent_id, issue_run_id=actor.run_id
                )
            )
        else:
            value = publish_agent(
                session,
                change["agent_id"],
                AgentPublish(**change["after"], expected_revision=change["base_revision"]),
            )
        results.append(
            {
                "id": value["id"],
                "name": value["name"],
                "revision": value["revision"],
                "version_id": value["version_id"],
            }
        )
    return {
        "status": "applied",
        "agents": results,
        "message": "已发布；关联工作区和私聊的后续任务自动使用最新版，在途任务保留原快照。",
    }
