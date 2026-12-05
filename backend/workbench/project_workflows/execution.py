from copy import deepcopy
from json import dumps

from sqlalchemy import select

from workbench.assurance.service import input_coverage
from workbench.common import fingerprint, now
from workbench.conversations.models import ConversationExecution, Message, TaskCycle
from workbench.conversations.stages import execution_run, record_transition, stop_execution
from workbench.errors import DomainError
from workbench.issues.service import lock_graph
from workbench.permissions.policy import bind_policy, snapshot_policy
from workbench.policies import MAX_REQUEST_BYTES
from workbench.project_workflows.models import (
    NodeBinding,
    NodeRun,
    NodeSubmission,
    ProjectWorkflowRun,
    WorkflowEvent,
)
from workbench.project_workflows.preflight import check_artifact
from workbench.project_workflows.reuse_guard import MARKER, guard_reused_nodes
from workbench.project_workflows.schemas import Definition, StaticInput
from workbench.project_workflows.setup import task
from workbench.runtime.artifacts import describe_artifact
from workbench.runtime.models import ACTIVE_STATUSES, Artifact, IssueRun, RunStep


def event(db, run, kind, key=None, **data):
    db.add(WorkflowEvent(run_id=run.id, kind=kind, node_key=key, data=data))


def set_node(db, run, node, status, reason=None):
    if node.status == status and node.reason == reason:
        return
    node.status, node.reason = status, reason
    node.revision += 1
    node.updated_at = now()
    run.revision += 1
    event(db, run, "node_status", node.node_key, status=status, reason=reason)


def set_run(db, run, status):
    if run.status != status:
        run.status = status
        run.revision += 1
        event(db, run, "run_status", status=status)


def nodes_for(db, run):
    return {row.node_key: row for row in db.scalars(select(NodeRun).filter_by(run_id=run.id))}


def checked_actor(db, actor, required=()):
    from workbench.capabilities.authorization import freeze_authority
    from workbench.capabilities.service import enabled
    from workbench.catalog.service import check_skills
    from workbench.channels.models import Channel

    current = freeze_authority(db, actor["agent_id"])
    check_skills(db, [skill["id"] for skill in actor["skills"]])
    available = set(current["capability_ids"]) & {item["id"] for item in actor["capabilities"]}
    if set(required) - available or any(not enabled(db, identity) for identity in required):
        raise DomainError("permission_denied", "步骤所需权限已经撤销", 403)
    channel = actor.get("channel")
    if channel:
        record = db.get(Channel, channel["id"])
        if not record or not record.enabled:
            raise DomainError("model_unavailable", "工作流冻结的模型连接已禁用", 409)


def resolve_bindings(db, node, spec, nodes, snapshot, item):
    from workbench.conversations.models import Material

    bindings = []
    for key, link in spec.inputs.items():
        row = NodeBinding(node_run_id=node.id, input_key=key)
        if isinstance(link, StaticInput):
            source = snapshot["static"][key]
            row.source = {"kind": source["kind"], "id": source["id"]}
            row.content_hash = source["content_hash"]
            if source["kind"] == "artifact":
                row.artifact_id = check_artifact(db, source["id"], item).id
            elif source["kind"] == "material":
                material = db.get(Material, source["id"])
                if not material or material.content_hash != source["content_hash"]:
                    raise DomainError("input_not_ready", "所选材料不可用")
                task(db, item.project_id, material.conversation_id)
            else:
                row.source.update(
                    {
                        name: source.get(name)
                        for name in (
                            "version_id",
                            "representation_id",
                            "selector",
                            "include_images",
                        )
                    }
                )
        else:
            upstream = nodes[link.node_key]
            row.upstream_node_id = upstream.id
            if upstream.output_artifact_id:
                artifact = check_artifact(db, upstream.output_artifact_id, item)
                if link.approved_by:
                    approved = db.scalar(
                        select(NodeSubmission).filter_by(node_run_id=nodes[link.approved_by].id)
                    )
                    if (
                        not approved
                        or approved.artifact_id != artifact.id
                        or approved.content_hash != artifact.content_hash
                    ):
                        raise DomainError("review_stale", "确认对应的成果版本已变化", 409)
                row.artifact_id = artifact.id
                row.content_hash = artifact.content_hash
                row.source = {
                    "kind": "artifact",
                    "id": artifact.id,
                    "version": artifact.version,
                    "node_key": link.node_key,
                    "output_key": link.output_key,
                }
            else:
                submission = db.scalar(
                    select(NodeSubmission).filter_by(node_run_id=upstream.id, kind="input")
                )
                if not submission:
                    raise DomainError("missing_output", "上游缺少该命名成果")
                row.submission_id = submission.id
                row.content_hash = submission.content_hash
                row.source = {
                    "kind": "human_input",
                    "id": submission.id,
                    "node_key": link.node_key,
                    "output_key": link.output_key,
                }
        bindings.append(row)
    return bindings


def queue(db, run, node, spec, snapshot, item, bindings, store, reused_node_ids):
    from workbench.attachments.schemas import AttachmentRef
    from workbench.attachments.service import freeze_refs
    from workbench.attachments.store import BlobStore

    inputs = deepcopy(snapshot["inputs"])
    if reused_node_ids:
        inputs[MARKER] = reused_node_ids
    actor = deepcopy(snapshot["actor"])
    checked_actor(db, actor, spec.required_capability_ids)
    execution_id = node.planned_execution_id
    if snapshot["next_authorization"]:
        current = snapshot_policy(db, actor["agent_id"])
        if current != actor["permissions"] or current["config"].get("execution_id") != "next":
            raise DomainError("permission_denied", "一次性授权已被使用或改动", 403)
        actor["permissions"] = bind_policy(db, actor["agent_id"], execution_id)
    fields = set(AttachmentRef.model_fields)
    selected = [
        AttachmentRef.model_validate({key: ref[key] for key in fields if key in ref})
        for ref in inputs["attachment_refs"]
    ]
    if selected:
        freeze_refs(db, item.id, selected, BlobStore.from_artifacts(store.root))
    references = {reference["id"]: reference for reference in inputs["references"]}
    for binding in bindings:
        if binding.artifact_id and binding.artifact_id not in references:
            artifact = db.get(Artifact, binding.artifact_id)
            producer = db.get(IssueRun, artifact.issue_run_id)
            references[artifact.id] = {
                "kind": "artifact",
                "conversation_id": producer.conversation_id,
                **describe_artifact(artifact, store.read(artifact)),
            }
        if binding.submission_id:
            submission = db.get(NodeSubmission, binding.submission_id)
            references[submission.id] = {
                "kind": "workflow_input",
                "id": submission.id,
                "name": binding.input_key,
                "content_hash": submission.content_hash,
                "content": dumps(submission.data["values"], ensure_ascii=False, allow_nan=False),
            }
    inputs["references"] = list(references.values())
    inputs["context_policy"]["reference_ids"] = list(
        dict.fromkeys(
            [
                *references,
                *(ref["attachment_id"] for ref in inputs["attachment_refs"]),
            ]
        )
    )
    coverage = input_coverage(db, inputs["work_notebook"], inputs["references"])
    if not coverage["complete"] and not inputs["work_notebook"]["data"].get(
        "allow_partial_sources"
    ):
        raise DomainError("input_not_ready", "所需上游资料不完整", details=coverage)
    if len(dumps(inputs, ensure_ascii=False).encode("utf-8")) > MAX_REQUEST_BYTES:
        raise DomainError("context_limit", "合并后的步骤输入超过现有资料上限")
    cycle = TaskCycle(
        conversation_id=item.id,
        max_calls=snapshot["max_calls"],
        execution_mode=snapshot["execution_mode"],
    )
    message = Message(
        conversation_id=item.id,
        role="user",
        author_name="项目工作流",
        content=snapshot["instruction"],
        references=inputs["references"],
    )
    db.add_all([cycle, message])
    db.flush()
    plan = {
        "parser": "explicit-graph-v1",
        "dependency_contract_version": 1,
        "configuration_resolution_version": 1,
        "execution_policy_version": 1,
        "goal": snapshot["instruction"],
        "participants": [actor],
        "cycle_id": cycle.id,
        "max_calls": snapshot["max_calls"],
        "execution_mode": snapshot["execution_mode"],
        "execution_limits": {
            "total_timeout_seconds": snapshot["total_timeout_seconds"],
            "time_slice_seconds": snapshot["total_timeout_seconds"],
            "max_active_steps": 1,
        },
        "scope": "task",
        "live_handoffs": False,
        "delegation": {},
        "project_workflow_run_id": run.id,
        "project_workflow_node_id": node.id,
        "steps": [
            {
                "key": spec.key,
                "member_id": actor["member_id"],
                "name": actor["name"],
                "instruction": spec.instruction,
                "ordinal": 0,
                "depends_on": [],
                "input_step_keys": [],
                "required_capability_ids": spec.required_capability_ids,
            }
        ],
    }
    execution = ConversationExecution(
        id=execution_id,
        conversation_id=item.id,
        source_message_id=message.id,
        plan=plan,
        inputs=inputs,
        status="queued",
        request_key=f"project-flow:{node.id}",
        request_hash=fingerprint(plan),
    )
    db.add(execution)
    db.flush()
    item.active_cycle_id, item.active_task_execution_id = cycle.id, execution.id
    if item.stage != "running":
        record_transition(
            db,
            item,
            item.stage,
            "running",
            f"project-flow:{node.id}",
            execution.request_hash,
            [execution.id],
        )
    node.execution_id = execution.id


def ready(db, run, node, spec, nodes, store):
    snapshot = run.snapshot["nodes"][spec.key]
    item = task(db, snapshot["inputs"]["project_workflow_project_id"], node.conversation_id)
    reused_node_ids = reused_ancestors(run, spec, nodes)
    guard_reused_nodes(db, item.project_id, reused_node_ids, store=store)
    bindings = resolve_bindings(db, node, spec, nodes, snapshot, item)
    db.add_all(bindings)
    if spec.kind == "agent":
        queue(db, run, node, spec, snapshot, item, bindings, store, reused_node_ids)
        set_node(db, run, node, "queued")
    else:
        set_node(
            db, run, node, "awaiting_input" if spec.kind == "human_input" else "awaiting_review"
        )


def reused_ancestors(run, spec, nodes):
    if not any(node.reused_from_node_run_id for node in nodes.values()):
        return []
    predecessors = {
        entry["key"]: entry.get("depends_on", []) for entry in run.snapshot["definition"]["nodes"]
    }
    pending, seen, reused = list(spec.depends_on), set(), []
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        node = nodes[key]
        if node.reused_from_node_run_id:
            reused.append(node.id)
        pending.extend(predecessors[key])
    return sorted(reused)


def sync_agent(db, run, node, spec):
    execution = db.get(ConversationExecution, node.execution_id)
    underlying = execution_run(db, execution)
    state = underlying.status if underlying else execution.status
    reason = (
        {
            "code": underlying.finish_reason or "execution_failed",
            "message": underlying.error or "执行需要处理",
        }
        if underlying
        else None
    )
    if state == "succeeded":
        outputs = list(
            db.scalars(
                select(Artifact)
                .join(RunStep, Artifact.producer_step_id == RunStep.id)
                .where(
                    Artifact.issue_run_id == underlying.id,
                    RunStep.key == spec.key,
                    Artifact.output_slot == spec.key,
                    Artifact.is_current.is_(True),
                )
            )
        )
        if len(outputs) != 1 or outputs[0].validation.get("delivery_status") != "submitted":
            set_node(
                db,
                run,
                node,
                "blocked",
                {"code": "missing_output", "message": "步骤未发布所需的正式成果"},
            )
            return
        node.output_artifact_id = outputs[0].id
        set_node(db, run, node, "succeeded")
    elif state in ("failed", "partial", "skipped", "cancelled"):
        set_node(
            db,
            run,
            node,
            "failed",
            reason or {"code": "execution_failed", "message": execution.error or "执行失败"},
        )
    elif state in ("paused", "pause_requested"):
        set_node(db, run, node, "paused", reason)
    elif state in ("running", "queued"):
        set_node(db, run, node, state)


def finish(db, run, nodes, status):
    set_run(db, run, status)
    run.finished_at = now()
    for node in nodes.values():
        node.reservation_released_at = run.finished_at


def reconcile_run(db, run, store):
    specs = Definition.model_validate(run.snapshot["definition"]).nodes
    nodes = nodes_for(db, run)
    if run.stop_intent:
        active = False
        for node in nodes.values():
            if node.execution_id:
                execution = db.get(ConversationExecution, node.execution_id)
                stop_execution(db, execution, cancel=True)
                if execution.status in ACTIVE_STATUSES:
                    active = True
                    continue
            if node.status not in ("succeeded", "failed", "changes_requested"):
                set_node(db, run, node, "cancelled")
        if active:
            set_run(db, run, "cancelling")
        else:
            finish(db, run, nodes, run.stop_intent)
        return
    for spec in specs:
        node = nodes[spec.key]
        if node.execution_id and node.status not in ("succeeded", "failed"):
            sync_agent(db, run, node, spec)
    for spec in specs:
        node = nodes[spec.key]
        if node.execution_id or (
            node.status != "pending" and (node.reason or {}).get("code") != "upstream_failed"
        ):
            continue
        parents = [nodes[key].status for key in spec.depends_on]
        if any(status in ("failed", "blocked", "paused") for status in parents):
            set_node(
                db,
                run,
                node,
                "blocked",
                {"code": "upstream_failed", "message": "上游有尚需处理的步骤"},
            )
        elif all(status == "succeeded" for status in parents):
            try:
                with db.begin_nested():
                    ready(db, run, node, spec, nodes, store)
            except DomainError as exc:
                set_node(
                    db,
                    run,
                    node,
                    "blocked",
                    {"code": exc.code, "message": exc.message, "details": exc.details},
                )
    states = {node.status for node in nodes.values()}
    if states == {"succeeded"}:
        finish(db, run, nodes, "completed")
    elif states & {"queued", "running"}:
        set_run(db, run, "running")
    else:
        set_run(db, run, "needs_attention")


def reconcile(db, store):
    active = list(
        db.scalars(
            select(ProjectWorkflowRun.id)
            .where(ProjectWorkflowRun.finished_at.is_(None))
            .order_by(ProjectWorkflowRun.last_polled_at, ProjectWorkflowRun.id)
            .limit(12)
        )
    )
    if not active:
        return
    lock_graph(db)
    for run in db.scalars(
        select(ProjectWorkflowRun).where(
            ProjectWorkflowRun.id.in_(active), ProjectWorkflowRun.finished_at.is_(None)
        )
    ):
        run.last_polled_at = now()
        reconcile_run(db, run, store)
