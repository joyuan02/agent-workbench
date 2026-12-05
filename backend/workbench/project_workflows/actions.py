from math import isfinite

from sqlalchemy import select

from workbench.assurance.schemas import Notebook, NotebookUpdate
from workbench.assurance.service import latest_notebook, save_notebook, with_review_questions
from workbench.common import fingerprint, new_id
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.conversations.recovery import retry_execution
from workbench.conversations.stages import resume_execution
from workbench.errors import Conflict, DomainError, NotFound
from workbench.project_workflows.execution import (
    checked_actor,
    event,
    nodes_for,
    reconcile_run,
    resolve_bindings,
    set_node,
    set_run,
)
from workbench.project_workflows.models import (
    NodeBinding,
    NodeRun,
    NodeSubmission,
    ProjectWorkflowRun,
)
from workbench.project_workflows.preflight import check_artifact, prepare
from workbench.project_workflows.schemas import Definition, NodeInput
from workbench.project_workflows.setup import revision, task
from workbench.runtime.delivery_routes import apply_artifact_review
from workbench.runtime.delivery_schemas import ArtifactReview
from workbench.runtime.protocol import require_compatible_workers


def preview(db, flow, data, settings, store):
    snapshot, errors, warnings, plan = prepare(db, flow, data, settings, store)
    result = {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "workflow_revision": flow.draft_revision,
        "preview_hash": fingerprint(snapshot) if snapshot else None,
        "nodes": [
            {
                "key": key,
                "conversation_id": entry["conversation_id"],
                "agent_version_id": entry["actor"]["agent_version_id"] if entry["actor"] else None,
                "static_inputs": list(entry["static"]),
            }
            for key, entry in (snapshot or {}).get("nodes", {}).items()
        ],
    }
    if data.change_review:
        result["change_plan"] = plan
    return result


def start(db, flow, data, settings, store):
    require_compatible_workers(db)
    if db.scalar(
        select(ProjectWorkflowRun.id).where(
            ProjectWorkflowRun.project_workflow_id == flow.id,
            ProjectWorkflowRun.finished_at.is_(None),
        )
    ):
        raise Conflict("该工作流已有尚未结束的运行")
    snapshot, errors, _, plan = prepare(db, flow, data, settings, store)
    if errors or fingerprint(snapshot) != data.preview_hash:
        raise DomainError("preview_stale", "配置或资料已变化，请重新预检", 409, {"errors": errors})
    run = ProjectWorkflowRun(
        project_workflow_id=flow.id,
        snapshot=snapshot,
        snapshot_hash=data.preview_hash,
        predecessor_run_id=data.predecessor_run_id,
    )
    db.add(run)
    db.flush()
    reuse = {row["key"]: row["reuse"] for row in (plan or {}).get("nodes", []) if row.get("reuse")}
    nodes = {}
    for key, spec in snapshot["nodes"].items():
        prior = reuse.get(key)
        nodes[key] = NodeRun(
            run_id=run.id,
            node_key=key,
            conversation_id=spec["conversation_id"],
            planned_execution_id=new_id() if spec["actor"] and not prior else None,
            reused_from_node_run_id=prior["origin_node_run_id"] if prior else None,
            output_artifact_id=prior["artifact_id"] if prior else None,
        )
    db.add_all(nodes.values())
    event(db, run, "run_created")
    db.flush()
    if reuse:
        for spec in Definition.model_validate(snapshot["definition"]).nodes:
            prior = reuse.get(spec.key)
            if prior is None:
                continue
            node = nodes[spec.key]
            item = task(db, flow.project_id, node.conversation_id)
            db.add_all(resolve_bindings(db, node, spec, nodes, snapshot["nodes"][spec.key], item))
            event(
                db,
                run,
                "node_reused",
                spec.key,
                source_run_id=prior["origin_run_id"],
                source_node_run_id=prior["origin_node_run_id"],
                output_artifact_id=prior["artifact_id"],
            )
            set_node(db, run, node, "succeeded")
        db.flush()
    return {"run_id": run.id}


def node_for(db, run, key):
    node = db.scalar(select(NodeRun).filter_by(run_id=run.id, node_key=key))
    if not node:
        raise NotFound("工作流步骤")
    spec = next(
        node
        for node in Definition.model_validate(run.snapshot["definition"]).nodes
        if node.key == key
    )
    return node, spec


def require_active(run):
    if run.finished_at or run.stop_intent:
        raise Conflict("该批次已结束或正在收尾")


def submit(db, run, key, data):
    require_active(run)
    node, spec = node_for(db, run, key)
    revision(node, data.expected_revision)
    if node.status != "awaiting_input":
        raise Conflict("步骤当前未等待人工输入")
    fields = {field.key: field for field in spec.fields}
    if set(data.values) - fields.keys():
        raise DomainError("input_invalid", "提交包含未知字段")
    for field in fields.values():
        value = data.values.get(field.key)
        if value is None or value == "":
            if field.required:
                raise DomainError("input_invalid", f"请填写{field.label}")
            continue
        valid = (
            (
                field.type == "text"
                and isinstance(value, str)
                and value.strip()
                and len(value) <= field.max_length
            )
            or (field.type == "boolean" and type(value) is bool)
            or (
                field.type == "number"
                and type(value) in (int, float)
                and isfinite(value)
                and (field.min is None or value >= field.min)
                and (field.max is None or value <= field.max)
            )
        )
        if not valid:
            raise DomainError("input_invalid", f"{field.label}格式或取值范围不正确")
    db.add(
        NodeSubmission(
            node_run_id=node.id,
            kind="input",
            content_hash=fingerprint(data.values),
            data={"values": data.values},
        )
    )
    set_node(db, run, node, "succeeded")
    db.flush()
    return {"node_key": key, "status": node.status}


def adopt(db, artifact, source, data):
    saved = latest_notebook(db, source.id)
    local = Notebook.model_validate(saved["data"])
    reviewed = with_review_questions(db, source, local)
    known = {question.key: question for question in reviewed.questions}
    for risk in data.unresolved_items:
        question = known.get(risk.key)
        if not question:
            continue
        local.questions = [prior for prior in local.questions if prior.key != risk.key]
        local.questions.append(
            question.model_copy(
                update={
                    "status": "accepted_risk",
                    "owner_decision": True,
                    "source_artifact_id": artifact.id,
                    "decision_for_artifact_id": artifact.id,
                    "resolution": risk.reason[:1500],
                    "basis": risk.reason,
                }
            )
        )
    local.adopted_artifact_id = artifact.id
    try:
        save_notebook(db, source, NotebookUpdate(expected_revision=saved["revision"], data=local))
    except Conflict as exc:
        raise DomainError("acceptance_blocked", exc.message, 409, exc.details) from exc


def decide(db, run, key, data, store):
    require_active(run)
    node, spec = node_for(db, run, key)
    revision(node, data.expected_revision)
    if node.status != "awaiting_review":
        raise Conflict("步骤当前未等待成果确认")
    if spec.final:
        from workbench.project_workflows.reuse_guard import guard_run

        guard_run(db, run, store=store)
    binding = db.scalar(
        select(NodeBinding).filter_by(node_run_id=node.id, input_key=spec.review_input_key)
    )
    item = db.get(Conversation, node.conversation_id)
    if (
        not binding
        or binding.artifact_id != data.artifact_id
        or binding.content_hash != data.expected_hash
    ):
        raise DomainError("review_stale", "当前待确认的成果版本已变化", 409)
    artifact = check_artifact(db, data.artifact_id, item)
    if not artifact.is_current or artifact.content_hash != data.expected_hash:
        raise DomainError("review_stale", "当前待确认的成果版本已变化", 409)
    accepted = data.action != "request_changes"
    if not accepted:
        if not data.note.strip() or not data.target_node_key:
            raise DomainError("decision_invalid", "退回时请填写修改意见和目标步骤")
        _target, target_spec = node_for(db, run, data.target_node_key)
        if target_spec.kind != "agent":
            raise DomainError("decision_invalid", "请选择需要修订的智能体步骤")
    if data.action == "accept_with_conditions" and (
        not data.note.strip() or not data.unresolved_items
    ):
        raise DomainError("decision_invalid", "带条件采纳须填写未决事项、理由和后续处理")
    if data.action == "approve" and data.unresolved_items:
        raise DomainError("decision_invalid", "请使用带条件采纳记录未决事项")
    if len({risk.key for risk in data.unresolved_items}) != len(data.unresolved_items):
        raise DomainError("decision_invalid", "未决事项不能重复")
    if accepted and spec.final:
        source = spec.inputs[spec.review_input_key]
        assert isinstance(source, NodeInput)
        producer = nodes_for(db, run)[source.node_key]
        producer_task = db.get(Conversation, producer.conversation_id)
        adopt(db, artifact, producer_task, data)
        from workbench.conversations.stages import record_transition

        if producer_task.stage != "completed":
            record_transition(
                db,
                producer_task,
                producer_task.stage,
                "completed",
                f"project-adopt:{node.id}",
                fingerprint(data.model_dump()),
                [producer.execution_id],
            )
    apply_artifact_review(
        db,
        artifact.id,
        ArtifactReview(expected_hash=data.expected_hash, accepted=accepted, note=data.note),
    )
    record = {**data.model_dump(mode="json"), "reviewed_version": artifact.version}
    db.add(
        NodeSubmission(
            node_run_id=node.id,
            kind="decision",
            artifact_id=artifact.id,
            content_hash=artifact.content_hash,
            data=record,
        )
    )
    set_node(db, run, node, "succeeded" if accepted else "changes_requested")
    if not accepted:
        run.stop_intent = "changes_requested"
        set_run(db, run, "cancelling")
    db.flush()
    reconcile_run(db, run, store)
    return {"node_key": key, "status": node.status, "run_status": run.status}


def run_command(db, run, data, settings, store):
    require_active(run)
    if data.action == "cancel":
        run.stop_intent = "cancelled"
        set_run(db, run, "cancelling")
        reconcile_run(db, run, store)
        return {"status": run.status}
    node, spec = node_for(db, run, data.node_key)
    revision(node, data.expected_revision)
    if data.action == "recheck_blocked_node" and node.status == "blocked" and not node.execution_id:
        set_node(db, run, node, "pending")
    elif data.action in ("retry_failed_node", "continue_node") and node.execution_id:
        require_compatible_workers(db)
        execution = db.get(ConversationExecution, node.execution_id)
        checked_actor(db, execution.plan["participants"][0], spec.required_capability_ids)
        item = db.get(Conversation, node.conversation_id)
        for bound in db.scalars(select(NodeBinding).filter_by(node_run_id=node.id)):
            if bound.artifact_id:
                check_artifact(db, bound.artifact_id, item)
        if (
            data.action == "retry_failed_node"
            and node.status == "failed"
            and not node.output_artifact_id
        ):
            retry_execution(db, item, execution, settings, frozen=True)
        elif data.action == "continue_node" and node.status == "paused":
            resume_execution(db, execution)
        else:
            raise Conflict("当前状态无法执行此操作")
        set_node(db, run, node, execution.status)
    else:
        raise Conflict("当前状态无法执行此操作")
    reconcile_run(db, run, store)
    return {"node_key": node.node_key, "status": node.status}
