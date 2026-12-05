"""Conservative reuse approval from durable execution and binding evidence."""

from hashlib import sha256

from sqlalchemy import select

from workbench.capabilities.models import CapabilityOperation
from workbench.conversations.models import ConversationExecution
from workbench.errors import DomainError
from workbench.permissions.models import ToolOperation
from workbench.project_workflows import impact
from workbench.project_workflows.models import NodeBinding, NodeRun, ProjectWorkflowRun
from workbench.project_workflows.schemas import NodeInput
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep, StepAttempt

MESSAGES = {
    "reuse_verified": "沿用已核对的正式成果及其确切来源",
    "reuse_affected": "已变更或尚待确认的步骤需要重新运行",
    "reuse_reviewed": "人工审查对象或有独立职责约束的步骤需要重新运行",
    "reuse_upstream": "至少一个依赖步骤不能沿用，需要重新运行",
    "reuse_scope": "步骤或来源的当前权限、工具范围或资料状态无法确认",
    "reuse_origin": "原节点缺少一次完整、可核对的单步骤执行记录",
    "reuse_bindings": "原执行的实际输入与本次绑定无法逐项核对",
}


def _reason(code):
    return {"code": code, "message": MESSAGES[code]}


def _protected(definition):
    distinct = {role for pair in definition.distinct_roles for role in pair}
    reviewed = set()
    for step in definition.nodes:
        link = step.inputs.get(step.review_input_key) if step.kind == "review" else None
        if isinstance(link, NodeInput):
            reviewed.add(link.node_key)
    return reviewed | {step.key for step in definition.nodes if step.role_key in distinct}


def _clean(snapshot):
    actor, inputs = snapshot.get("actor") or {}, snapshot.get("inputs") or {}
    permissions = (actor.get("permissions") or {}).get("config", {})
    driver = actor.get("runtime_driver") or {}
    return bool(
        actor
        and not actor.get("capabilities")
        and not permissions.get("execution_id")
        and permissions.get("expires_at") is None
        and driver.get("kind") == "model"
        and driver.get("id") in {"demo", "configured", "channel"}
        and not inputs.get("memory")
        and not inputs.get("history")
        and not snapshot.get("next_authorization")
        and not impact._dynamic_input(snapshot, False)
        and not any(ref.get("include_images") for ref in inputs.get("attachment_refs", []))
    )


def _original(db, baseline, node):
    candidate = node
    run = baseline
    visited = set()
    while candidate and candidate.id not in visited:
        if (
            not run
            or run.project_workflow_id != baseline.project_workflow_id
            or run.status != "completed"
            or run.finished_at is None
            or candidate.run_id != run.id
            or candidate.status != "succeeded"
            or candidate.output_artifact_id != node.output_artifact_id
            or candidate.conversation_id != node.conversation_id
            or candidate.node_key != node.node_key
        ):
            return None
        parent = candidate.reused_from_node_run_id
        if not parent:
            return (run, candidate) if candidate.execution_id else None
        if candidate.execution_id:
            return None
        visited.add(candidate.id)
        candidate = db.get(NodeRun, parent)
        previous = db.get(ProjectWorkflowRun, candidate.run_id) if candidate else None
        if not previous or previous.finished_at is None or previous.finished_at > run.created_at:
            return None
        run = previous
    return None


def _receipt(db, node, artifact):
    execution = db.get(ConversationExecution, node.execution_id)
    issue = db.get(IssueRun, artifact.issue_run_id)
    if (
        not execution
        or not issue
        or execution.conversation_id != node.conversation_id
        or execution.plan.get("project_workflow_run_id") != node.run_id
        or execution.plan.get("project_workflow_node_id") != node.id
        or issue.conversation_id != node.conversation_id
        or issue.workflow_run_id != execution.workflow_id
        or issue.status != "succeeded"
        or issue.manifest.get("execution_id") != execution.id
        or issue.manifest.get("project_workflow_run_id") != node.run_id
        or issue.used_calls != 1
    ):
        return None
    steps = list(db.scalars(select(RunStep).where(RunStep.issue_run_id == issue.id).limit(2)))
    if len(steps) != 1:
        return None
    step = steps[0]
    if (
        step.id != artifact.producer_step_id
        or step.key != node.node_key
        or step.status != "succeeded"
        or step.attempt_count != 1
        or step.delivery_repairs
    ):
        return None
    attempts = list(db.scalars(select(StepAttempt).where(StepAttempt.step_id == step.id).limit(2)))
    if len(attempts) != 1:
        return None
    attempt = attempts[0]
    if (
        attempt.status != "succeeded"
        or not attempt.finished_at
        or artifact.validation.get("source_attempt_id") != attempt.id
        or artifact.validation.get("publication_attempt_id") != attempt.id
        or not attempt.response
        or sha256(attempt.response.encode()).hexdigest() != artifact.content_hash
        or attempt.request.get("note_ids")
        or attempt.request.get("tool_receipts")
        or attempt.request.get("memory_snapshot")
        or attempt.request.get("case_ids")
        or (attempt.request.get("context_manifest") or {}).get("reads")
        or (attempt.tool_response or {}).get("failure")
        or (attempt.tool_response or {}).get("code")
        or artifact.validation.get("web_citations")
        or artifact.validation.get("navigation_operation_ids")
        or artifact.validation.get("execution_evidence")
    ):
        return None
    for operation in (ToolOperation, CapabilityOperation):
        if db.scalar(select(operation.id).where(operation.issue_run_id == issue.id).limit(1)):
            return None
    actual_actor = db.scalar(select(AgentRun).filter_by(issue_run_id=issue.id, slot=step.slot))
    return (actual_actor.snapshot, attempt.request) if actual_actor else None


def _verify_bindings(db, origin, specification, snapshot, planned):
    recorded = {
        item.input_key: item
        for item in db.scalars(select(NodeBinding).where(NodeBinding.node_run_id == origin.id))
    }
    if recorded.keys() != specification.inputs.keys():
        return None
    ids, attachments = set(), set()
    for key, link in specification.inputs.items():
        binding = recorded[key]
        if binding.submission_id:
            return None
        if isinstance(link, NodeInput):
            selected = planned[link.node_key]
            parent = db.get(NodeRun, binding.upstream_node_id)
            if (
                not parent
                or parent.run_id != origin.run_id
                or parent.node_key != link.node_key
                or parent.output_artifact_id != selected["artifact_id"]
                or binding.artifact_id != selected["artifact_id"]
                or binding.content_hash != selected["content_hash"]
                or binding.source.get("output_key") != link.output_key
            ):
                return None
            ids.add(binding.artifact_id)
            continue
        ref = snapshot.get("static", {}).get(key)
        if (
            not ref
            or binding.upstream_node_id
            or binding.content_hash != ref.get("content_hash")
            or binding.source.get("id") != ref.get("id")
            or binding.source.get("kind") != ref.get("kind")
        ):
            return None
        if ref["kind"] == "attachment":
            keys = ("version_id", "representation_id", "selector", "include_images")
            if any(binding.source.get(field) != ref.get(field) for field in keys):
                return None
            attachments.add((ref["version_id"], ref["representation_id"]))
        else:
            if ref["kind"] == "artifact" and binding.artifact_id != ref["id"]:
                return None
            ids.add(ref["id"])
    return ids, attachments


def _evidence_matches(request, expected, actor):
    manifest = request.get("context_manifest")
    if (
        not isinstance(manifest, dict)
        or request.get("agent_version_id") != actor.get("agent_version_id")
        or request.get("skill_ids") != [skill["id"] for skill in actor["skills"]]
        or request.get("capabilities") != []
        or request.get("attachment_media")
        or any(
            item.get("kind")
            not in {"material", "artifact", "attachment", "project_background", "skill"}
            for item in manifest.get("sources", [])
        )
    ):
        return False
    loaded = manifest.get("loaded") or {}
    if (
        not isinstance(loaded.get("reference_ids"), list)
        or not isinstance(loaded.get("artifact_ids"), list)
        or loaded.get("message_ids") != []
        or loaded.get("memory_entry_ids") != []
    ):
        return False
    actual_ids = set(loaded["reference_ids"]) | set(loaded["artifact_ids"])
    actual_attachments = {
        (row.get("version_id"), row.get("representation_id"))
        for row in loaded.get("attachments") or []
    }
    return expected == (actual_ids, actual_attachments)


def _candidate(db, flow, store, baseline, node, spec, snapshot, planned):
    from workbench.project_workflows.execution import checked_actor
    from workbench.project_workflows.reuse_guard import guard_reused_nodes

    if not _clean(snapshot) or spec.required_capability_ids:
        return None, "reuse_scope"
    if not node or not node.output_artifact_id:
        return None, "reuse_origin"
    original = _original(db, baseline, node)
    artifact = db.get(Artifact, node.output_artifact_id)
    if not original or not artifact:
        return None, "reuse_origin"
    if (
        not artifact.is_current
        or artifact.output_slot != spec.key
        or artifact.validation.get("delivery_status") != "submitted"
        or artifact.validation.get("human_review") not in (None, "pending")
        or artifact.validation.get("reviews")
    ):
        return None, "reuse_scope"
    origin_run, origin = original
    original_definition = impact.parse_definition(origin_run.snapshot)
    previous = origin_run.snapshot.get("nodes", {}).get(spec.key, {})
    previous_spec = (
        next((step for step in original_definition.nodes if step.key == spec.key), None)
        if original_definition
        else None
    )
    if (
        not previous_spec
        or not _clean(previous)
        or spec.key in _protected(original_definition)
        or impact._contract(previous_spec) != impact._contract(spec)
        or impact._dependencies(previous_spec) != impact._dependencies(spec)
        or previous_spec.inputs != spec.inputs
        or previous.get("instruction") != snapshot.get("instruction")
        or any(impact._compare(previous, snapshot, spec))
    ):
        return None, "reuse_origin"
    durable = _receipt(db, origin, artifact)
    if not durable:
        return None, "reuse_origin"
    actual_actor, request = durable
    expected = _verify_bindings(db, origin, spec, previous, planned)
    if (
        expected is None
        or impact._actor({"actor": actual_actor}) != impact._actor(snapshot)
        or not _evidence_matches(request, expected, snapshot["actor"])
    ):
        return None, "reuse_bindings"
    try:
        checked_actor(db, snapshot["actor"])
        store.read(artifact)
        guard_reused_nodes(db, flow.project_id, [origin.id], store=store)
    except (DomainError, OSError, ValueError):
        return None, "reuse_scope"
    return {
        "baseline_run_id": baseline.id,
        "node_run_id": node.id,
        "origin_run_id": origin_run.id,
        "origin_node_run_id": origin.id,
        "artifact_id": artifact.id,
        "content_hash": artifact.content_hash,
    }, "reuse_verified"


def apply(db, flow, store, baseline, definition, snapshots, review, change_plan):
    """Annotate a preflight plan; an ineligible node remains scheduled for execution."""
    rows = {row["key"]: row for row in change_plan["nodes"]}
    for row in rows.values():
        row["execution"] = "run"
    if review.strategy != "affected_only":
        return
    change_plan["execution_mode"] = "affected_only"
    previous = impact.parse_definition(baseline.snapshot)
    protected = _protected(definition) | (_protected(previous) if previous else set())
    baseline_nodes = {
        node.node_key: node
        for node in db.scalars(select(NodeRun).where(NodeRun.run_id == baseline.id))
    }
    steps = {step.key: step for step in definition.nodes}
    eligible, evaluated = {}, set()

    def evaluate(key):
        if key in evaluated:
            return
        evaluated.add(key)
        step, row = steps[key], rows[key]
        parents = impact._dependencies(step)
        for parent in sorted(parents):
            evaluate(parent)
        if row["status"] != "unchanged" or step.kind != "agent":
            reason = "reuse_affected"
        elif key in protected:
            reason = "reuse_reviewed"
        elif parents - eligible.keys():
            reason = "reuse_upstream"
        else:
            selected, reason = _candidate(
                db,
                flow,
                store,
                baseline,
                baseline_nodes.get(key),
                step,
                snapshots.get(key) or {},
                eligible,
            )
            if selected:
                eligible[key] = selected
                row.update(execution="reuse", reuse=selected)
        row["reuse_reason"] = _reason(reason)

    for key in steps:
        evaluate(key)
