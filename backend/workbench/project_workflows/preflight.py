from copy import deepcopy

from pydantic import ValidationError
from sqlalchemy import or_, select

from workbench.attachments.context import validate_media_actors
from workbench.attachments.models import AttachmentVersion
from workbench.attachments.schemas import AttachmentRef
from workbench.common import fingerprint
from workbench.conversations.inputs import actor_snapshot, freeze_inputs
from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    ConversationMember,
    Material,
    Message,
)
from workbench.conversations.schemas import RunSettings, TaskRequest
from workbench.errors import DomainError
from workbench.framework.context_policy import ContextPolicy
from workbench.policies import MAX_REQUEST_BYTES
from workbench.project_workflows import impact, reuse
from workbench.project_workflows.definition import indexed, validate_definition
from workbench.project_workflows.models import NodeRun, NodeSubmission, ProjectWorkflowRun
from workbench.project_workflows.reservations import assert_free
from workbench.project_workflows.schemas import Definition, NodeInput, StaticInput
from workbench.project_workflows.setup import agent_version, get, revision, task
from workbench.projects.service import describe_background, get_project
from workbench.runtime.models import ACTIVE_STATUSES, Artifact, IssueRun


def check_artifact(db, identity, target):
    artifact = get(db, Artifact, identity)
    producer = db.get(IssueRun, artifact.issue_run_id)
    source = (
        db.get(Conversation, producer.conversation_id)
        if producer and producer.conversation_id
        else None
    )
    message = db.scalar(select(Message).filter_by(artifact_id=identity))
    if (
        not source
        or source.project_id != target.project_id
        or source.kind != "workspace"
        or not message
        or not artifact.validation.get("nonempty")
        or artifact.validation.get("delivery_status") != "submitted"
        or artifact.output_slot.startswith("interrupted-")
    ):
        raise DomainError("input_scope_denied", "请选择本项目可用的正式成果", 403)
    from workbench.resources.scopes import require_message

    require_message(db, message, target.id, set())
    return artifact


def ensure_idle(db, item):
    assert_free(db, item.id)
    execution = db.scalar(
        select(ConversationExecution.id)
        .where(
            ConversationExecution.conversation_id == item.id,
            ConversationExecution.status.in_((*ACTIVE_STATUSES, "draft")),
        )
        .limit(1)
    )
    run = db.scalar(
        select(IssueRun.id)
        .where(
            or_(IssueRun.conversation_id == item.id, IssueRun.issue_id == item.issue_id),
            IssueRun.status.in_(ACTIVE_STATUSES),
        )
        .limit(1)
    )
    if execution or run:
        raise DomainError(
            "task_busy", "任务有草稿或活动运行，请先处理", 409, {"conversation_id": item.id}
        )


def static_values(db, item, node, sources, submitted):
    references, attachments, materials, artifacts = {}, [], [], []
    for input_key, link in node.inputs.items():
        if not isinstance(link, StaticInput):
            continue
        source = submitted.get(link.source_key)
        if not source or sources[link.source_key].kind != source.kind:
            raise DomainError("input_not_ready", "请提供所需资料", details={"input_key": input_key})
        references[input_key] = source.model_dump(mode="json")
        if source.kind == "artifact":
            check_artifact(db, source.id, item)
            artifacts.append(source.id)
        elif source.kind == "material":
            material = get(db, Material, source.id)
            task(db, item.project_id, material.conversation_id)
            materials.append(source.id)
        else:
            attachments.append(
                AttachmentRef.model_validate(
                    {
                        **source.scope,
                        "attachment_id": source.id,
                        "version_id": source.version,
                    }
                )
            )
    return references, materials, artifacts, attachments


def node_snapshot(db, flow, node, sources, data, settings, store, revision_note):
    mapping = flow.mapping.get(node.key) or {}
    item = task(db, flow.project_id, mapping.get("conversation_id"))
    ensure_idle(db, item)
    refs, materials, artifacts, attachments = static_values(
        db, item, node, sources, data.static_bindings
    )
    options = RunSettings.model_validate(item.run_settings)
    policy = ContextPolicy(mode="dependencies", memory_entry_ids=[])
    instruction = node.instruction or node.title
    if revision_note:
        instruction += "\n\n上一轮退回意见\n" + revision_note
    request = TaskRequest(
        content=instruction,
        context_mode="independent",
        context_policy=policy,
        material_ids=list(dict.fromkeys(materials)),
        artifact_ids=list(dict.fromkeys(artifacts)),
        attachment_refs=attachments,
        execution_mode=options.execution_mode,
        max_calls=options.max_calls,
    )
    actor = None
    if node.kind == "agent":
        version_id = flow.role_bindings.get(node.role_key)
        if not version_id:
            raise DomainError("role_binding_required", "请选择这个职责的智能体版本")
        version = agent_version(db, version_id)
        member = (
            db.get(ConversationMember, mapping.get("member_id"))
            if mapping.get("member_id")
            else None
        )
        if (
            not member
            or not member.active
            or member.conversation_id != item.id
            or db.get(type(version), member.agent_version_id).agent_id != version.agent_id
        ):
            raise DomainError("role_binding_required", "任务成员与选定的智能体版本不匹配")
        actor = actor_snapshot(
            db,
            member,
            settings,
            overrides=[("task", options.execution.model_dump())],
            pinned_version=version,
        )
        if set(node.required_capability_ids) - {cap["id"] for cap in actor["capabilities"]}:
            raise DomainError("permission_denied", "所选智能体缺少步骤所需的功能权限", 403)
    inputs = freeze_inputs(
        db,
        item,
        request,
        store,
        participants=[actor] if actor else [],
        check_coverage=False,
        include_shared_parameters=node.use_shared_parameters,
    )
    inputs["memory"] = None
    inputs["project_workflow_project_id"] = flow.project_id
    project = get_project(db, flow.project_id)
    inputs["project_background"] = (
        describe_background(project) if node.use_project_background else None
    )
    if actor:
        from workbench.capabilities.service import configured_provider

        if actor["runtime_driver"]["kind"] == "agent_executor" and not inputs.get(
            "environment_connection"
        ):
            raise DomainError("environment_missing", "请先为对应任务配置隔离工程环境")
        for identity in node.required_capability_ids:
            provider = configured_provider(db, identity)
            reason = (
                provider.availability(inputs, actor["agent_id"]) if provider.availability else None
            )
            if reason:
                raise DomainError("required_capability_unavailable", reason)
        validate_media_actors(
            inputs["attachment_refs"],
            {
                "participants": [actor],
                "steps": [
                    {"member_id": actor["member_id"], "key": node.key},
                ],
            },
            context_policy=policy.model_dump(),
        )
    refs_by_id = {ref["id"]: ref for ref in inputs["references"]}
    attachments_by_id = {
        (ref["attachment_id"], ref["version_id"], ref["representation_id"]): ref
        for ref in inputs["attachment_refs"]
    }
    for ref in refs.values():
        if ref["kind"] == "attachment":
            representation = ref["scope"].get("representation_id")
            if not representation:
                representation = db.get(AttachmentVersion, ref["version"]).current_representation_id
            frozen = attachments_by_id.get((ref["id"], ref["version"], representation))
            if not frozen:
                raise DomainError("attachment_not_ready", "附件派生表示已有变化，请重新预检", 409)
            ref.update(frozen)
            ref["content_hash"] = fingerprint(ref)
        else:
            ref["content_hash"] = refs_by_id[ref["id"]]["content_hash"]
    return {
        "conversation_id": item.id,
        "inputs": inputs,
        "actor": actor,
        "instruction": instruction,
        "execution_mode": options.execution_mode,
        "max_calls": options.max_calls,
        "total_timeout_seconds": options.total_timeout_seconds,
        "static": refs,
        "next_authorization": node.key in data.next_authorizations,
    }


def prepare(db, flow, data, settings, store):
    revision(flow, data.expected_revision, "draft_revision")
    project = get_project(db, flow.project_id, writable=True)
    notes, snapshots, errors, warnings = {}, {}, [], []
    inherited, plan = {}, None
    baseline = (
        db.get(ProjectWorkflowRun, data.change_review.baseline_run_id)
        if data.change_review
        else None
    )
    if data.change_review and not (
        baseline
        and baseline.project_workflow_id == flow.id
        and baseline.status == "completed"
        and baseline.finished_at is not None
    ):
        return (
            None,
            [
                {
                    "code": "baseline_invalid",
                    "message": "请选择同一工作流已完成验收的运行作为基线",
                }
            ],
            [],
            None,
        )
    if data.predecessor_run_id:
        predecessor = get(db, ProjectWorkflowRun, data.predecessor_run_id)
        if predecessor.project_workflow_id != flow.id or not predecessor.finished_at:
            raise DomainError("predecessor_invalid", "请选择本工作流已结束的运行")
        for decision in db.scalars(
            select(NodeSubmission)
            .join(NodeRun, NodeSubmission.node_run_id == NodeRun.id)
            .where(NodeRun.run_id == predecessor.id)
        ):
            if decision.data.get("action") == "request_changes":
                notes[decision.data["target_node_key"]] = decision.data["note"]
    try:
        definition = Definition.model_validate(flow.definition)
        nodes = validate_definition(definition)
        if set(notes) - nodes.keys():
            raise DomainError("predecessor_invalid", "退回指定的修订步骤已被移除")
        sources = indexed(definition.sources)
    except DomainError as exc:
        return None, [{"code": exc.code, "message": exc.message, **exc.details}], [], None
    submitted = data.static_bindings
    if baseline:
        submitted, inherited = impact.inherit_static_bindings(
            baseline.snapshot, definition, submitted
        )
        unknown_nodes = sorted(set(data.change_review.force_rerun_node_keys) - nodes.keys())
        if unknown_nodes:
            errors.append(
                {
                    "code": "invalid_change_nodes",
                    "message": "强制重跑的步骤已不在当前工作流中",
                    "node_keys": unknown_nodes,
                }
            )
    effective = data.model_copy(update={"static_bindings": submitted})
    if set(data.static_bindings) - sources.keys() or set(data.next_authorizations) - nodes.keys():
        errors.append({"code": "invalid_binding", "message": "引用了未定义的资料或步骤"})
    for key, node in nodes.items():
        try:
            snapshots[key] = node_snapshot(
                db, flow, node, sources, effective, settings, store, notes.get(key)
            )
            impact.check_inherited(node, snapshots[key], inherited)
            if (
                snapshots[key]["actor"]
                and snapshots[key]["actor"]["agent_config"]["model"]["provider"] == "demo"
            ):
                warnings.append(
                    {"code": "demo_model", "message": "此节点使用演示模型", "node_key": key}
                )
        except (DomainError, ValidationError) as exc:
            if isinstance(exc, DomainError):
                errors.append(
                    {"code": exc.code, "message": exc.message, "node_key": key, **exc.details}
                )
            else:
                errors.append(
                    {
                        "code": "input_not_ready",
                        "message": "资料版本或范围格式不正确",
                        "node_key": key,
                    }
                )
    chosen = {}
    for node in snapshots.values():
        actor = node["actor"]
        if node["next_authorization"] and (
            not actor or actor["permissions"]["config"].get("execution_id") != "next"
        ):
            errors.append(
                {"code": "permission_denied", "message": "所选步骤没有待绑定的一次性授权"}
            )
        elif node["next_authorization"] and actor["agent_id"] in chosen:
            errors.append({"code": "permission_denied", "message": "一次性授权只能绑定一个步骤"})
        elif node["next_authorization"]:
            chosen[actor["agent_id"]] = True
    if not errors:
        role_agents = {
            nodes[key].role_key: value["actor"]["agent_id"]
            for key, value in snapshots.items()
            if value["actor"]
        }
        for left, right in definition.distinct_roles:
            if (
                left in role_agents
                and right in role_agents
                and role_agents[left] == role_agents[right]
            ):
                errors.append({"code": "distinct_roles", "message": "互斥职责须由不同智能体承担"})
        for key, node in nodes.items():
            item = snapshots[key]
            available = {
                ref.get("conversation_id")
                for ref in item["inputs"]["references"]
                if ref["kind"] == "artifact"
            }
            available.update(
                snapshots[link.node_key]["conversation_id"]
                for link in node.inputs.values()
                if isinstance(link, NodeInput) and nodes[link.node_key].kind == "agent"
            )
            book = item["inputs"]["work_notebook"]["data"]
            missing = sorted(set(book["required_task_ids"]) - available)
            if item["actor"] and missing and not book.get("allow_partial_sources"):
                errors.append(
                    {
                        "code": "input_not_ready",
                        "message": "任务台账要求的上游尚未绑定",
                        "node_key": key,
                        "missing_task_ids": missing,
                    }
                )
    if baseline:
        plan = impact.plan(
            baseline.snapshot,
            definition,
            snapshots,
            data.change_review,
            inherited,
            impact.note_sensitive_keys(db, baseline.id),
        )
        reuse.apply(db, flow, store, baseline, definition, snapshots, data.change_review, plan)
    if errors:
        return None, errors, warnings, plan
    snapshot = {
        "schema_version": 1,
        "definition": deepcopy(flow.definition),
        "nodes": snapshots,
        "template_version_id": flow.template_version_id,
        "workflow_revision": flow.draft_revision,
        "project_revision": project.revision,
        "predecessor_run_id": data.predecessor_run_id,
    }
    if baseline:
        snapshot["change_review"] = {
            "baseline_run_id": baseline.id,
            "baseline_snapshot_hash": baseline.snapshot_hash,
            "force_rerun_node_keys": sorted(set(data.change_review.force_rerun_node_keys)),
            "strategy": data.change_review.strategy,
        }
        snapshot["change_plan"] = plan
    if len(str(snapshot).encode("utf-8")) > MAX_REQUEST_BYTES * 10:
        raise DomainError("context_limit", "本批次的冻结资料过长，请拆分流程")
    return snapshot, [], warnings, plan
