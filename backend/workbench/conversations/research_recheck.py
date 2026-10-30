"""An explicit new research execution; old answers and frozen inputs remain intact."""

from copy import deepcopy

from sqlalchemy import select

from workbench.capabilities.authorization import frozen_authority
from workbench.capabilities.models import CapabilityOperation
from workbench.common import fingerprint, new_id
from workbench.conversations.inputs import actor_snapshot
from workbench.conversations.models import ConversationExecution, ConversationMember, Message
from workbench.errors import Conflict
from workbench.resources.connections import freeze
from workbench.resources.schemas import ResearchPolicy
from workbench.runtime.models import ACTIVE_STATUSES


def restrict_management(actor):
    actor["permissions"] = deepcopy(actor.get("permissions", {}))
    for name, rule in actor["permissions"].get("config", {}).get("rules", {}).items():
        if name not in ("agents.read", "skills.read"):
            rule["mode"] = "deny"


def recheck(session, item, execution, settings):
    from workbench.conversations.recovery import start_for_recovery
    from workbench.conversations.stages import pending_executions
    from workbench.conversations.task_plan import execution_run

    run = execution_run(session, execution)
    if not run or run.status in ACTIVE_STATUSES or item.archived:
        raise Conflict("请先结束或取消原执行，再创建新的联网核验")
    if pending_executions(session, item):
        raise Conflict("当前会话还有未结束执行，请先处理后再联网核验")
    source = session.get(Message, execution.source_message_id)
    raw = deepcopy(execution.inputs.get("research", {}))
    if raw.get("mode", "off") == "off" or not raw.get("connection_id"):
        raise Conflict("原执行没有联网连接，请编辑会话后重新提交问题")
    if session.scalar(
        select(CapabilityOperation.id)
        .where(
            CapabilityOperation.issue_run_id == run.id,
            CapabilityOperation.snapshot["effect"].as_string() == "write",
            CapabilityOperation.status.in_(("applied", "unknown", "running")),
        )
        .limit(1)
    ):
        raise Conflict("原执行包含外部写操作，请明确新任务范围，不能通过联网核验自动重复")
    policy = ResearchPolicy.model_validate(raw)
    inputs = deepcopy(execution.inputs)
    inputs.update(
        research=policy.model_dump(),
        research_policy_version=2,
        research_connection=freeze(session, raw["connection_id"], "research"),
        wait_for=[],
        research_recheck_only=True,
    )
    eid = new_id()
    plan = deepcopy(execution.plan)
    for key in ("superseded_by", "reuse_steps", "rerun_from", "invalidated_step_keys"):
        plan.pop(key, None)
    plan.update(
        goal=plan.get("goal") or source.content,
        research_recheck_of=execution.id,
        scope="task",
        cycle_id=item.active_cycle_id,
    )
    for actor in plan["participants"]:
        member = session.get(ConversationMember, actor["member_id"])
        if not member or member.conversation_id != item.id:
            raise Conflict("原参与成员已移除，请重新安排任务")
        fresh = actor_snapshot(session, member, settings, eid, actor.get("execution_layers"))
        fresh["permissions"] = actor["permissions"]
        restrict_management(fresh)
        fresh["capability_authorization"] = deepcopy(frozen_authority(actor))
        actor.update(fresh)
    for definition in plan["steps"]:
        if definition.get("actor_snapshot"):
            restrict_management(definition["actor_snapshot"])
    message = Message(
        conversation_id=item.id,
        role="user",
        author_name="我",
        content="按新策略重新联网核验：" + source.content,
        references=deepcopy(source.references),
    )
    session.add(message)
    session.flush()
    result = ConversationExecution(
        id=eid,
        conversation_id=item.id,
        source_message_id=message.id,
        plan=plan,
        inputs=inputs,
        status="queued",
        request_key="research-recheck:" + eid,
        request_hash=fingerprint({"source": execution.id, "plan": plan, "inputs": inputs}),
    )
    session.add(result)
    session.flush()
    item.active_task_execution_id = result.id
    start_for_recovery(session, item, result)
    return result
