"""Compare frozen workflow inputs, then propagate known changes through declared links."""

from collections import defaultdict

from pydantic import ValidationError
from sqlalchemy import select

from workbench.common import fingerprint
from workbench.conversations.models import ConversationExecution
from workbench.errors import DomainError
from workbench.project_workflows.models import NodeRun
from workbench.project_workflows.schemas import Definition, NodeInput, StaticBinding, StaticInput
from workbench.runtime.delivery_models import ReviewNote
from workbench.runtime.models import IssueRun, RunStep

# Compare what the next execution receives. Stage transitions and notebook
# revision counters can move when a run completes without changing its inputs.
ACTOR_FIELDS = (
    "agent_version_id",
    "agent_config",
    "member_id",
    "name",
    "responsibility",
    "active_experiences",
    "skills",
    "runtime_driver",
    "effective_runtime",
    "configured_connection",
    "permissions",
    "capabilities",
    "capability_authorization",
    "channel",
)
NODE_INPUT_FIELDS = ("description", "mode", "context_policy")
RESOURCE_FIELDS = (
    "research",
    "research_connection",
    "environment",
    "environment_connection",
    "scenario",
    "cases",
)
RUN_FIELDS = ("execution_mode", "max_calls", "total_timeout_seconds", "next_authorization")
ATTACHMENT_FIELDS = (
    "version_id",
    "representation_id",
    "sha256",
    "representation_sha256",
    "selector",
    "include_images",
)

REASONS = {
    "node_added": "此步骤是当前流程新增的",
    "node_forced": "已手动标记此步骤需要重跑",
    "contract_changed": "步骤职责、指令、输入或输出约定有变化",
    "dependencies_changed": "步骤的依赖或审查关系有变化",
    "task_changed": "绑定的任务或任务要求有变化",
    "actor_changed": "执行人、指令、Skill、模型或权限配置有变化",
    "resources_changed": "步骤的资料来源或工具配置有变化",
    "background_changed": "本步骤引用的项目背景有变化",
    "notebook_changed": "本步骤使用的台账或共享参数有变化",
    "run_settings_changed": "执行设置或一次性授权有变化",
    "static_input_changed": "此资料的版本、内容或读取范围有变化",
    "frozen_context_unavailable": "冻结输入不完整，无法判断此步骤是否与基线一致",
    "unfrozen_dependencies": "外部资料、工具结果或转交意见可能变化，需要人工确认",
    "human_step": "需要重新提交本次人工输入或审查决定",
    "upstream_changed": "依赖的上游步骤有变化",
    "upstream_uncertain": "依赖的上游步骤需要人工确认",
}


def parse_definition(snapshot):
    try:
        return Definition.model_validate(snapshot.get("definition"))
    except ValidationError:
        return None


def _pick(data, keys):
    return {key: data.get(key) for key in keys}


def static_facts(ref):
    if not isinstance(ref, dict) or not isinstance(ref.get("id"), str):
        return None
    if ref.get("kind") == "attachment":
        if (
            not all(ref.get(key) for key in ATTACHMENT_FIELDS[:4])
            or not isinstance(ref.get("selector"), dict)
            or not isinstance(ref.get("include_images"), bool)
        ):
            return None
        return {"kind": "attachment", "id": ref["id"], **_pick(ref, ATTACHMENT_FIELDS)}
    if ref.get("kind") not in {"artifact", "material"} or not ref.get("content_hash"):
        return None
    return _pick(ref, ("kind", "id", "content_hash"))


def inherit_static_bindings(baseline, definition, overrides):
    """Restore only exact, unambiguous slots from the old checked snapshot."""
    old_definition = parse_definition(baseline)
    used = {
        item.source_key
        for node in definition.nodes
        for item in node.inputs.values()
        if isinstance(item, StaticInput)
    }
    kinds = {source.key: source.kind for source in definition.sources}
    candidates = defaultdict(list)
    if old_definition:
        for node in old_definition.nodes:
            static = baseline.get("nodes", {}).get(node.key, {}).get("static", {})
            for key, item in node.inputs.items():
                if isinstance(item, StaticInput) and item.source_key in used:
                    candidates[item.source_key].append(static_facts(static.get(key)))
    merged, inherited = dict(overrides), {}
    for key, seen in candidates.items():
        if (
            key in merged
            or not seen[0]
            or seen[0]["kind"] != kinds.get(key)
            or any(ref != seen[0] for ref in seen)
        ):
            continue
        ref = seen[0]
        if ref["kind"] == "attachment":
            merged[key] = StaticBinding(
                kind="attachment",
                id=ref["id"],
                version=ref["version_id"],
                scope=_pick(ref, ("representation_id", "selector", "include_images")),
            )
        else:
            merged[key] = StaticBinding(kind=ref["kind"], id=ref["id"])
        inherited[key] = ref
    return merged, inherited


def check_inherited(node, snapshot, inherited):
    for key, link in node.inputs.items():
        if not isinstance(link, StaticInput) or link.source_key not in inherited:
            continue
        ref = static_facts(snapshot["static"].get(key))
        if ref != inherited[link.source_key]:
            raise DomainError(
                "baseline_input_stale",
                "基线冻结资料的版本或内容已无法核对，请显式选择资料版本",
                409,
                {"input_key": key},
            )


def _reason(code, **details):
    return {"code": code, "message": REASONS[code], **details}


def _contract(step):
    return step.model_dump(mode="json", exclude={"depends_on", "inputs", "title"})


def _dependencies(step):
    return {
        *step.depends_on,
        *(
            key
            for link in step.inputs.values()
            if isinstance(link, NodeInput)
            for key in (link.node_key, link.approved_by)
            if key
        ),
    }


def _background(inputs):
    value = inputs.get("project_background")
    return _pick(value, ("id", "title", "content_hash")) if value else None


def _notebook(inputs):
    fields = _pick(
        inputs.get("work_notebook", {}).get("data", {}),
        (
            "parameters",
            "checks",
            "claims",
            "questions",
            "experiences",
            "target_stage",
            "required_task_ids",
            "allow_partial_sources",
            "auto_review",
            "review_agent_id",
            "revision_agent_id",
            "max_review_cycles",
            "review_chain",
        ),
    )
    fields["experiences"] = [
        entry for entry in fields["experiences"] or [] if entry.get("status") == "adopted"
    ]
    return fields


def _task(snapshot, inputs):
    return {
        **_pick(inputs, NODE_INPUT_FIELDS),
        "conversation_id": snapshot.get("conversation_id"),
        "issue_context": _pick(
            inputs.get("issue_context") or {}, ("background", "constraints", "acceptance")
        ),
    }


def _actor(snapshot):
    actor = snapshot.get("actor") or {}
    fields = _pick(actor, ACTOR_FIELDS)
    if (actor.get("agent_config") or {}).get("model", {}).get("provider") == "configured":
        fields["endpoint_fingerprint"] = actor.get("endpoint_fingerprint")
    return fields


def _compare(previous, current, step):
    known, unknown = [], []
    if not previous or not current or "inputs" not in previous or "inputs" not in current:
        return known, [_reason("frozen_context_unavailable")]
    before, after = previous["inputs"], current["inputs"]
    groups = (
        ("task_changed", _task(previous, before), _task(current, after)),
        ("actor_changed", _actor(previous), _actor(current)),
        ("resources_changed", _pick(before, RESOURCE_FIELDS), _pick(after, RESOURCE_FIELDS)),
        ("background_changed", _background(before), _background(after)),
        ("notebook_changed", _notebook(before), _notebook(after)),
        ("run_settings_changed", _pick(previous, RUN_FIELDS), _pick(current, RUN_FIELDS)),
    )
    for code, old, new in groups:
        if fingerprint(old) != fingerprint(new):
            known.append(_reason(code))
    for key in sorted(step.inputs):
        if not isinstance(step.inputs[key], StaticInput):
            continue
        left = static_facts(previous.get("static", {}).get(key))
        right = static_facts(current.get("static", {}).get(key))
        if not left or not right:
            unknown.append(_reason("frozen_context_unavailable", input_key=key))
        elif fingerprint(left) != fingerprint(right):
            known.append(
                _reason(
                    "static_input_changed",
                    input_key=key,
                    previous_version_id=left.get("version_id") or left["id"],
                    current_version_id=right.get("version_id") or right["id"],
                )
            )
    return known, unknown


def _dynamic_input(snapshot, has_notes):
    if not snapshot or not snapshot.get("actor"):
        return False
    inputs, actor = snapshot["inputs"], snapshot["actor"]
    return bool(
        has_notes
        or (inputs.get("research") or {}).get("mode", "off") != "off"
        or inputs.get("environment_connection")
        or inputs.get("scenario")
        or inputs.get("cases")
        or (actor.get("runtime_driver") or {}).get("kind") == "agent_executor"
        or snapshot.get("next_authorization")
    )


def note_sensitive_keys(db, baseline_id):
    # Current workflow runs explicitly exclude queued conversation notes.
    # An old run may still have consumed a note before that rule was added.
    return set(
        db.scalars(
            select(NodeRun.node_key)
            .join(ConversationExecution, ConversationExecution.id == NodeRun.execution_id)
            .join(IssueRun, IssueRun.workflow_run_id == ConversationExecution.workflow_id)
            .join(RunStep, RunStep.issue_run_id == IssueRun.id)
            .join(ReviewNote, ReviewNote.delivered_step_id == RunStep.id)
            .where(NodeRun.run_id == baseline_id)
        )
    )


def plan(baseline, definition, snapshots, change_review, inherited, notes_for_nodes):
    old = parse_definition(baseline)
    old_steps = {step.key: step for step in old.nodes} if old else {}
    old_snapshots = baseline.get("nodes") or {}
    steps = {step.key: step for step in definition.nodes}
    direct, uncertain = {}, {}
    strength = {"unchanged": 0, "needs_confirmation": 1, "rerun": 2}
    forced = set(change_review.force_rerun_node_keys)
    for key, step in steps.items():
        previous = old_steps.get(key)
        known, unknown = [], []
        if key in forced:
            known.append(_reason("node_forced"))
        if not old:
            unknown.append(_reason("frozen_context_unavailable"))
        elif not previous:
            known.append(_reason("node_added"))
        else:
            before, after = old_snapshots.get(key), snapshots.get(key)
            if _contract(previous) != _contract(step) or (
                step.kind == "agent"
                and before
                and after
                and before.get("instruction") != after.get("instruction")
            ):
                known.append(_reason("contract_changed"))
            if previous.inputs != step.inputs or set(previous.depends_on) != set(step.depends_on):
                known.append(_reason("dependencies_changed"))
            seen, gaps = _compare(before, after, step)
            known.extend(seen)
            unknown.extend(gaps)
        if step.kind != "agent":
            unknown.append(_reason("human_step"))
        if _dynamic_input(snapshots.get(key), key in notes_for_nodes):
            unknown.append(_reason("unfrozen_dependencies"))
        direct[key], uncertain[key] = known, unknown

    def status(key):
        if key not in states:
            own = (
                "rerun" if direct[key] else "needs_confirmation" if uncertain[key] else "unchanged"
            )
            states[key] = max([own, *(status(parent) for parent in parents[key])], key=strength.get)
        return states[key]

    parents = {key: sorted(_dependencies(step)) for key, step in steps.items()}
    states = {}
    rows = []
    for key in steps:
        reasons = direct[key] + uncertain[key]
        for parent in parents[key]:
            if status(parent) != "unchanged":
                reasons.append(
                    _reason(
                        "upstream_changed" if states[parent] == "rerun" else "upstream_uncertain",
                        upstream_node_key=parent,
                    )
                )
        rows.append({"key": key, "status": status(key), "reasons": reasons})
    return {
        "baseline_run_id": change_review.baseline_run_id,
        "execution_mode": "full_rerun",
        "inherited_source_keys": sorted(inherited),
        "nodes": rows,
        "removed_node_keys": sorted(old_steps.keys() - steps.keys()),
    }
