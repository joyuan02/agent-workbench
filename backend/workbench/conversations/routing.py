"""Resolve library roles without mutating membership during plan previews."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import list_agents
from workbench.conversations.mentions import bind_mentions, command_text
from workbench.conversations.models import Conversation
from workbench.conversations.planner import SERIAL, compile_plan
from workbench.conversations.registry import add_member, describe_member, get_members
from workbench.conversations.schemas import MemberCreate, TaskRequest
from workbench.errors import DomainError
from workbench.policies import MAX_STEPS
from workbench.runtime.execution_policy import automatic


def candidates(session: Session, item: Conversation) -> list[dict]:
    result = [describe_member(session, member) for member in get_members(session, item.id)]
    if item.kind == "private":
        return result
    existing = {m["agent_id"] for m in result}
    for agent in list_agents(session):
        if agent["id"] not in existing:
            result.append(
                {
                    "id": "library:" + agent["id"],
                    "agent_id": agent["id"],
                    "agent_version_id": agent["version_id"],
                    "alias": agent["name"],
                    "agent_name": agent["name"],
                    "instructions": "",
                    "active": True,
                }
            )
    return result


def resolve_plan(
    session: Session, item: Conversation, data: TaskRequest
) -> tuple[dict, list[dict]]:
    members = candidates(session, item)
    from workbench.runtime.execution_policy import inherit_request

    data = inherit_request(data, item)
    command, members = bind_mentions(data.content, [m.model_dump() for m in data.mentions], members)
    owner = next((m for m in members if m["agent_id"] == item.owner_agent_id), None)
    recipients = data.recipient_ids or ([owner["id"]] if owner else [])
    cleaned = command_text(command)
    # A leading handoff is relative to the chosen initial owner.
    prefix = cleaned.split("@")[0]
    named_initial = any(
        (m["alias"] if m["alias"].endswith("智能体") else m["alias"] + "智能体") in prefix
        for m in members
    )
    if owner and not named_initial and SERIAL.search(prefix) and "@" in cleaned:
        command = "@" + owner["alias"] + " " + command
    if owner and "@" not in cleaned and owner.get("instructions"):
        local = next((m for m in get_members(session, item.id) if m.id == owner["id"]), None)
        duties = owner["instructions"]
        if local:
            duties, members = bind_mentions(duties, local.instruction_mentions, members)
        if "@" in command_text(duties):
            command = "@" + owner["alias"] + " " + command + "。" + duties
    if data.steps:
        from workbench.framework.graph import explicit_plan

        plan = explicit_plan(data.steps, members)
    else:
        plan = compile_plan(command, members, recipients)
        expand_responsibility_handoffs(session, item, plan, members)
        plan["dependency_contract_version"] = 1
        for step in plan["steps"]:
            step["depends_on"] = list(step["input_step_keys"])
    if not automatic(data.model_dump()) and len(plan["steps"]) > data.max_calls:
        raise DomainError("plan_budget", "步骤数量超过调用额度，请提高额度或减少步骤")
    # Keep internal stable tokens out of the visible instructions.
    for step in plan["steps"]:
        for member in members:
            for alias in member.get("routing_aliases", []):
                step["instruction"] = step["instruction"].replace(
                    "@" + alias, "@" + member["alias"]
                )
    return {
        **plan,
        "max_calls": data.max_calls,
        "execution_mode": data.execution_mode,
        "execution_policy_version": 1,
        "context_mode": data.context_mode,
        "execution_options": data.execution.model_dump(),
    }, members


def materialize_plan(session: Session, item: Conversation, plan: dict, members: list[dict]) -> dict:
    chosen = {s["member_id"] for s in plan["steps"]}
    mapping = {}
    for candidate in members:
        if candidate["id"] not in chosen:
            continue
        if candidate["id"].startswith("library:"):
            alias = candidate["alias"]
            existing = {m.alias for m in get_members(session, item.id, active=False)}
            if alias in existing:
                alias = alias[:85] + "·" + candidate["agent_id"][:8]
            member = add_member(
                session,
                item,
                MemberCreate(agent_version_id=candidate["agent_version_id"], alias=alias),
            )
            mapping[candidate["id"]] = member.id
    for step in plan["steps"]:
        step["member_id"] = mapping.get(step["member_id"], step["member_id"])
    return plan


def require_agent(session: Session, agent_id: str | None) -> AgentVersion | None:
    if agent_id is None:
        return None
    agent = session.get(Agent, agent_id)
    if agent is None or agent.deleted_at is not None:
        raise DomainError("agent_unavailable", "负责人或授权成员已删除，请重新选择")
    return session.scalar(
        select(AgentVersion).where(
            AgentVersion.agent_id == agent.id, AgentVersion.version == agent.revision
        )
    )


def expand_responsibility_handoffs(
    session: Session, item: Conversation, plan: dict, members: list[dict]
) -> None:
    """Task-local duties provide a default only when the task has no successor."""
    by_id = {m["id"]: m for m in members}
    local = {m.id: m for m in get_members(session, item.id)}
    processed = set()
    while True:
        parents = {key for s in plan["steps"] for key in s["input_step_keys"]}
        leaf = next(
            (
                s
                for s in plan["steps"]
                if s["key"] not in parents and s["key"] not in processed and not s.get("gate")
            ),
            None,
        )
        if leaf is None:
            return
        processed.add(leaf["key"])
        member = local.get(leaf["member_id"])
        if not member or not member.instructions or "@" not in command_text(member.instructions):
            continue
        duties, _ = bind_mentions(member.instructions, member.instruction_mentions, members)
        follow = compile_plan(duties, members, [member.id])
        if follow["steps"][0]["member_id"] != member.id:
            token = "__source_" + member.id.replace("-", "") + "__"
            by_id[member.id].setdefault("routing_aliases", []).append(token)
            follow = compile_plan("@" + token + " 执行当前职责，完成后 " + duties, members, [])
        children = follow["steps"][1:]
        if not children:
            continue
        if len(plan["steps"]) + len(children) > MAX_STEPS:
            raise DomainError(
                "plan_limit", "职责交接超过 12 步，可能存在循环；请明确有限的交接范围"
            )
        mapping = {follow["steps"][0]["key"]: leaf["key"]}
        for child in children:
            mapping[child["key"]] = "handoff-" + str(len(plan["steps"]) + 1)
            child = {
                **child,
                "key": mapping[child["key"]],
                "ordinal": leaf["ordinal"] + child["ordinal"],
                "input_step_keys": [mapping[k] for k in child["input_step_keys"]],
                **({"gate_key": mapping[child["gate_key"]]} if child.get("gate_key") else {}),
            }
            plan["steps"].append(child)
