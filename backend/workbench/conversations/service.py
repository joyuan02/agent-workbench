"""Message persistence and execution activation have separate entry points."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.common import fingerprint, new_id
from workbench.config import Settings
from workbench.conversations.inputs import actor_snapshot, freeze_inputs
from workbench.conversations.mentions import validate_mentions
from workbench.conversations.models import Conversation, ConversationExecution, Message
from workbench.conversations.registry import get_members
from workbench.conversations.routing import materialize_plan, resolve_plan
from workbench.conversations.schemas import TaskRequest
from workbench.errors import Conflict
from workbench.issues.service import lock_graph
from workbench.runtime.artifacts import ArtifactStore


@dataclass(frozen=True)
class PreparedExecution:
    """Server-validated input and actor for an isolated, single-step run."""

    actor: dict
    inputs: dict


def preview_plan(session: Session, item: Conversation, data: TaskRequest) -> dict:
    from workbench.conversations.preflight import warnings_for
    from workbench.conversations.task_plan import recovery_intent

    intent = recovery_intent(session, item, data)
    if intent:
        target = intent["execution"]
        from workbench.conversations.activity import step_details
        from workbench.conversations.task_plan import execution_run

        return {
            **target.plan,
            "steps": step_details(session, target, execution_run(session, target)),
            "operation": intent["action"],
            "target_execution_id": target.id,
            "notice": "恢复当前任务安排，保留已交付步骤、输入与后续接力",
            "warnings": warnings_for(session, item, target.plan),
        }
    plan, candidates = resolve_plan(session, item, data)
    plan.update(operation=data.intent, warnings=warnings_for(session, item, plan))
    from workbench.catalog.service import latest_version
    from workbench.memory.service import freeze_memory

    memory = freeze_memory(session, item)
    plan["input_preview"] = {
        "memory_revision": memory["revision"] if memory else None,
        "memory_epoch": memory["epoch"] if memory else None,
        "conversation_revision": item.revision,
        "reference_ids": [
            *data.message_ids,
            *data.material_ids,
            *data.artifact_ids,
            *(r.attachment_id for r in data.attachment_refs),
        ],
        "roles": [],
    }
    from workbench.framework.resolution import resolve

    selected = {s["member_id"] for s in plan["steps"]}
    roles = []
    for member in candidates:
        if member["id"] not in selected:
            continue
        version = latest_version(session, member["agent_version_id"])
        config, resolution = resolve(
            version.config,
            [
                ("task", item.run_settings.get("execution", {})),
                ("request", data.execution.model_dump()),
            ],
        )
        roles.append(
            {
                "name": member["alias"],
                "agent_version_id": version.id,
                "skill_version_ids": config["skill_version_ids"],
                "capability_ids": config.get("capability_ids", []),
                "model": config["model"],
                "resolution": resolution,
            }
        )
    plan["input_preview"]["roles"] = roles
    return plan


def activate_execution(
    session: Session,
    item: Conversation,
    execution: ConversationExecution,
    data: TaskRequest,
    settings: Settings,
    store: ArtifactStore,
    *,
    prepared: PreparedExecution | None = None,
) -> ConversationExecution:
    from workbench.conversations.recovery import retry_execution
    from workbench.conversations.task_plan import recovery_intent, register_plan
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    from workbench.runtime.execution_policy import inherit_request
    from workbench.runtime.protocol import require_compatible_workers

    data = inherit_request(data, item)

    require_compatible_workers(session)
    intent = recovery_intent(session, item, data)
    if intent:
        from workbench.memory.service import touch

        touch(session, item)
        target = intent["execution"]
        from workbench.conversations.stages import resume_execution

        if intent["action"] == "retry":
            retry_execution(session, item, target, settings, member_ids=intent["member_ids"])
        elif intent["action"] == "resume":
            resume_execution(session, target)
        execution.plan = {
            "steps": [],
            "operation": intent["action"],
            "target_execution_id": target.id,
        }
        execution.status = "succeeded"
        return execution
    if data.intent == "new_round" and item.kind == "workspace":
        from workbench.conversations.models import TaskCycle
        from workbench.conversations.stages import pending_executions

        if any(e.id != execution.id for e in pending_executions(session, item)):
            raise Conflict("请先结束或取消当前执行，再开始新一轮")
        from workbench.conversations.schemas import RunSettings

        cycle = TaskCycle(
            conversation_id=item.id,
            max_calls=RunSettings.model_validate(item.run_settings).max_calls,
            execution_mode=RunSettings.model_validate(item.run_settings).execution_mode,
        )
        session.add(cycle)
        session.flush()
        item.active_cycle_id = cycle.id
    plan, members = resolve_plan(session, item, data)
    materialize_plan(session, item, plan, members)
    selected = {step["member_id"] for step in plan["steps"]}
    layers = [
        ("task", item.run_settings.get("execution", {})),
        ("request", data.execution.model_dump()),
    ]
    members_by_id = {m.id: m for m in get_members(session, item.id)}
    if prepared:
        member = members_by_id[plan["steps"][0]["member_id"]]
        plan["participants"] = [{**prepared.actor, "member_id": member.id, "slot": member.id}]
    else:
        plan["participants"] = [
            actor_snapshot(session, m, settings, execution.id, layers)
            for m in members_by_id.values()
            if m.id in selected
        ]
    if set(data.step_overrides) - {s["key"] for s in plan["steps"]}:
        from workbench.errors import DomainError

        raise DomainError("step_override", "配置覆盖引用了不存在的步骤")
    for step in plan["steps"]:
        if step["key"] in data.step_overrides:
            step["actor_snapshot"] = actor_snapshot(
                session,
                members_by_id[step["member_id"]],
                settings,
                execution.id,
                [*layers, ("step", data.step_overrides[step["key"]].model_dump())],
            )
    plan["configuration_resolution_version"] = 1
    if item.kind == "workspace" and not item.owner_agent_id:
        item.owner_agent_id = next(
            p["agent_id"]
            for p in plan["participants"]
            if p["member_id"] == plan["steps"][0]["member_id"]
        )
    plan["cycle_id"] = item.active_cycle_id
    plan["execution_limits"] = {
        "total_timeout_seconds": item.run_settings.get("total_timeout_seconds", 3600),
        "time_slice_seconds": item.run_settings.get("total_timeout_seconds", 3600),
        "max_active_steps": item.run_settings.get("max_active_steps", 3),
    }
    plan["live_handoffs"] = item.kind == "workspace" and not prepared
    plan["delegation"] = dict(item.run_settings)
    from workbench.memory.service import capture_requirements, touch

    touch(session, item)
    capture_requirements(session, item, session.get(Message, execution.source_message_id))
    # A prepared message retains its submitted versions. Parsing completion never
    # silently changes a draft's inputs or resumes a business task.
    submitted_refs = execution.inputs.get("attachment_refs", [])
    if any(not ref.get("representation_id") for ref in submitted_refs):
        from workbench.errors import DomainError

        raise DomainError("attachment_not_ready", "附件尚未固定解析版本，请就绪后重新选择并发送")
    if submitted_refs:
        from workbench.attachments.schemas import AttachmentRef
        from workbench.attachments.service import freeze_refs
        from workbench.attachments.store import BlobStore

        submitted_refs = freeze_refs(
            session, item.id, submitted_refs, BlobStore.from_artifacts(store.root)
        )
        fields = set(AttachmentRef.model_fields)
        data = data.model_copy(
            update={
                "attachment_refs": [
                    AttachmentRef.model_validate({k: v for k, v in ref.items() if k in fields})
                    for ref in submitted_refs
                ]
            }
        )
    inputs = (
        prepared.inputs
        if prepared
        else freeze_inputs(session, item, data, store, plan["participants"])
    )
    if "project_background" in execution.inputs:
        inputs["project_background"] = execution.inputs["project_background"]
    if submitted_refs:
        inputs["attachment_refs"] = submitted_refs
    from workbench.attachments.context import validate_media_actors

    validate_media_actors(
        inputs.get("attachment_refs", []), plan, context_policy=inputs.get("context_policy")
    )
    # The source message already exists for a prepared request: don't inject it twice.
    inputs["history"] = [m for m in inputs["history"] if m["id"] != execution.source_message_id]
    if data.context_mode == "discussion":
        previous = session.scalar(
            select(ConversationExecution)
            .where(
                ConversationExecution.conversation_id == item.id,
                ConversationExecution.id != execution.id,
                ConversationExecution.status.in_(
                    ["queued", "running", "paused", "pause_requested"]
                ),
            )
            .order_by(ConversationExecution.created_at.desc())
            .limit(1)
        )
        if previous and previous.id not in inputs["wait_for"]:
            inputs["wait_for"].append(previous.id)
            if data.inherit_wait_outputs is None and inputs["context_policy"]["mode"] != "strict":
                inputs["wait_output_policy"] = "inherit"
    execution.plan, execution.inputs, execution.status, execution.error = (
        plan,
        inputs,
        "queued",
        None,
    )
    register_plan(session, item, execution, data)
    session.get(Message, execution.source_message_id).references = inputs["references"]
    session.flush()
    return execution


def submit_message(
    session: Session,
    item: Conversation,
    data: TaskRequest,
    key: str,
    settings: Settings,
    store: ArtifactStore,
) -> ConversationExecution:
    lock_graph(session)
    session.refresh(item)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    digest = fingerprint(data.model_dump())
    existing = session.scalar(
        select(ConversationExecution).where(
            ConversationExecution.conversation_id == item.id,
            ConversationExecution.request_key == key,
        )
    )
    if existing:
        if existing.request_hash != digest:
            raise Conflict("同一请求标识不能用于不同的消息")
        return existing
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, item.id)
    from workbench.runtime.execution_policy import inherit_request

    data = inherit_request(data, item)
    if item.archived:
        raise Conflict("请先恢复已归档的会话")
    validate_mentions(data.content, [m.model_dump() for m in data.mentions])
    should_run = data.execute and (item.kind == "private" or item.stage == "running")
    inputs = freeze_inputs(session, item, data, store, require_ready=should_run)
    message = Message(
        conversation_id=item.id,
        role="user",
        author_name="我",
        content=data.content,
        references=inputs["references"],
        case_ids=list(data.case_ids),
    )
    session.add(message)
    session.flush()
    execution = ConversationExecution(
        id=new_id(),
        conversation_id=item.id,
        source_message_id=message.id,
        plan={"steps": [], "request": data.model_dump()},
        inputs=inputs,
        status="draft" if data.execute and not should_run else "succeeded",
        request_key=key,
        request_hash=digest,
    )
    session.add(execution)
    session.flush()
    if should_run:
        activate_execution(session, item, execution, data, settings, store)
    return execution
