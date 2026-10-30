"""Optional structured delegation; model text never schedules another role."""

from copy import deepcopy

from pydantic import Field
from sqlalchemy import select

from workbench.catalog.models import Agent, AgentVersion
from workbench.common import StrictModel, fingerprint, now
from workbench.conversations.inputs import actor_snapshot
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.conversations.registry import add_member, get_members
from workbench.conversations.routing import require_agent
from workbench.conversations.schemas import MemberCreate
from workbench.errors import DomainError
from workbench.policies import MAX_STEPS
from workbench.runtime.models import AgentRun, RunStep
from workbench.runtime.service import emit

TOOL_NAME = "workbench_delegate_task"


class DelegateArgs(StrictModel):
    agent_id: str = Field(min_length=1, max_length=36)
    instruction: str = Field(min_length=1, max_length=4000)


def allowed_targets(session, run, step):
    task = session.get(Conversation, run.conversation_id) if run.conversation_id else None
    frozen = run.manifest.get("delegation", {})
    if not task or task.kind != "workspace" or task.stage != "running" or step.phase == "gate":
        return []
    actor = session.scalar(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
    )
    own_id = actor.snapshot.get("agent_id")
    ids = set()
    if frozen.get("allow_delegation") and task.run_settings.get("allow_delegation"):
        ids = set(frozen.get("delegate_agent_ids", [])) & set(
            task.run_settings.get("delegate_agent_ids", [])
        )
    # Declared successors are dispatched by the scheduler, without a model tool round.
    actors = {p["member_id"]: p["agent_id"] for p in run.manifest["participants"]}
    ids -= {
        actors[s["member_id"]]
        for s in run.manifest["steps"]
        if step.key in s["input_step_keys"] and s["member_id"] in actors
    }
    return list(
        session.scalars(
            select(Agent)
            .where(Agent.id.in_(ids), Agent.id != own_id, Agent.deleted_at.is_(None))
            .order_by(Agent.name)
        )
    )


def tool_definition(session, run, step):
    targets = allowed_targets(session, run, step)
    if not targets:
        return None
    schema = DelegateArgs.model_json_schema()
    schema["properties"]["agent_id"]["enum"] = [a.id for a in targets]
    return {
        "name": TOOL_NAME,
        "description": "在当前步骤交付后，将具体工作交给一名获授权的智能体。每步骤最多一次；不创建角色、不修改权限。可选成员："
        + "；".join(a.name + "=" + a.id for a in targets),
        "parameters": schema,
    }


def request_handoff(session, run, step, arguments):
    data = DelegateArgs.model_validate(arguments)
    actors = {p["member_id"]: p["agent_id"] for p in run.manifest["participants"]}
    existing = next(
        (
            s
            for s in run.manifest["steps"]
            if step.key in s["input_step_keys"] and actors.get(s["member_id"]) == data.agent_id
        ),
        None,
    )
    if existing:
        return {
            "status": "scheduled",
            "step_key": existing["key"],
            "message": "该成员已在当前安排中，当前步骤交付后自动启动；没有重复创建节点。",
        }
    if data.agent_id not in {a.id for a in allowed_targets(session, run, step)}:
        raise DomainError("delegation_denied", "此任务未授权调用该智能体", 403)
    manifest = deepcopy(run.manifest)
    handoffs = manifest.setdefault("handoffs", [])
    if any(h["source_key"] == step.key for h in handoffs):
        raise DomainError("handoff_limit", "本步骤已经提出交接，请先完成当前职责", 403)
    from workbench.runtime.execution_policy import automatic

    maximum = (
        MAX_STEPS
        if automatic(manifest["config"])
        else min(MAX_STEPS, manifest["config"]["max_calls"])
    )
    if len(manifest["steps"]) + sum(h["status"] == "pending" for h in handoffs) >= maximum:
        raise DomainError("plan_limit", "任务步骤已达上限，请交由用户决定后续工作", 403)
    handoffs.append(
        {
            "source_key": step.key,
            "agent_id": data.agent_id,
            "instruction": data.instruction,
            "status": "pending",
        }
    )
    manifest["manifest_hash"] = fingerprint(
        {k: v for k, v in manifest.items() if k != "manifest_hash"}
    )
    run.manifest = manifest
    return {"status": "queued", "message": "已记录交接，当前步骤交付后由调度器启动；对方尚未执行。"}


def activate_handoff(session, run, step, settings):
    manifest = deepcopy(run.manifest)
    handoff = next(
        (
            h
            for h in manifest.get("handoffs", [])
            if h["source_key"] == step.key and h["status"] == "pending"
        ),
        None,
    )
    if not handoff:
        return
    if handoff["agent_id"] not in {a.id for a in allowed_targets(session, run, step)}:
        handoff["status"] = "denied"
        manifest["manifest_hash"] = fingerprint(
            {k: v for k, v in manifest.items() if k != "manifest_hash"}
        )
        run.manifest = manifest
        emit(session, run.workflow_run_id, run.id, "handoff_denied", source=step.key)
        return
    task = session.get(Conversation, run.conversation_id)
    version = require_agent(session, handoff["agent_id"])
    member = next(
        (
            m
            for m in get_members(session, task.id)
            if session.get(AgentVersion, m.agent_version_id).agent_id == handoff["agent_id"]
        ),
        None,
    )
    if not member:
        name = session.get(Agent, handoff["agent_id"]).name
        used = {m.alias for m in get_members(session, task.id, active=False)}
        member = add_member(
            session,
            task,
            MemberCreate(
                agent_version_id=version.id,
                alias=name if name not in used else name[:85] + "·" + handoff["agent_id"][:8],
            ),
        )
    actor = session.scalar(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == member.id)
    )
    if not actor:
        source_actor = next(p for p in manifest["participants"] if p["slot"] == step.slot)
        layers = [
            (source, raw)
            for source, raw in source_actor.get("execution_layers", [])
            if source != "step"
        ]
        snapshot = actor_snapshot(session, member, settings, manifest["execution_id"], layers)
        actor = AgentRun(
            issue_run_id=run.id,
            slot=member.id,
            agent_version_id=snapshot["agent_version_id"],
            snapshot=snapshot,
        )
        session.add(actor)
        manifest["participants"].append(snapshot)
    key = "delegate-" + str(len(manifest["steps"]) + 1)
    definitions = {s["key"]: s for s in manifest["steps"]}
    reserved = any(
        s.get("delegated_from") and definitions[s["delegated_from"]]["ordinal"] == step.ordinal
        for s in manifest["steps"]
    )
    for definition in manifest["steps"]:
        if step.key in definition.get("depends_on", []):
            definition["depends_on"] = [
                key if k == step.key else k for k in definition["depends_on"]
            ]
        if definition["ordinal"] > step.ordinal and not reserved:
            definition["ordinal"] += 1
            stored = session.scalar(
                select(RunStep).where(
                    RunStep.issue_run_id == run.id, RunStep.key == definition["key"]
                )
            )
            stored.ordinal = definition["ordinal"]
        if step.key in definition["input_step_keys"]:
            definition["input_step_keys"] = [
                key if k == step.key else k for k in definition["input_step_keys"]
            ]
            stored = session.scalar(
                select(RunStep).where(
                    RunStep.issue_run_id == run.id, RunStep.key == definition["key"]
                )
            )
            stored.input_step_keys = definition["input_step_keys"]
    definition = {
        "key": key,
        "member_id": member.id,
        "name": member.alias,
        "ordinal": step.ordinal + 1,
        "input_step_keys": [step.key],
        "depends_on": [step.key],
        "instruction": handoff["instruction"],
        "delegated_from": step.key,
    }
    manifest["steps"].append(definition)
    revisions = manifest.setdefault("plan_revisions", [])
    revisions.append(
        {
            "revision": len(revisions) + 1,
            "reason": "authorized_handoff",
            "source_step_key": step.key,
            "added_step_key": key,
            "created_at": now(),
            "previous_manifest_hash": run.manifest.get("manifest_hash"),
        }
    )
    session.add(
        RunStep(
            issue_run_id=run.id,
            key=key,
            slot=member.id,
            ordinal=definition["ordinal"],
            phase="conversation",
            input_step_keys=[step.key],
        )
    )
    handoff["status"] = "scheduled"
    manifest["manifest_hash"] = fingerprint(
        {k: v for k, v in manifest.items() if k != "manifest_hash"}
    )
    run.manifest = manifest
    execution = session.get(ConversationExecution, manifest["execution_id"])
    execution.plan = {
        **execution.plan,
        "steps": manifest["steps"],
        "participants": manifest["participants"],
    }
    emit(
        session,
        run.workflow_run_id,
        run.id,
        "handoff_scheduled",
        source=step.key,
        target=member.alias,
        instruction=handoff["instruction"],
    )
