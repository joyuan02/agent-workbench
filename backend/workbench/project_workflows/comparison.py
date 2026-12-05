"""Compare ended workflow records without reading source bodies or model prompts."""

from collections import defaultdict

from pydantic import ValidationError
from sqlalchemy import select

from workbench.attachments.models import Attachment, AttachmentVersion
from workbench.attachments.schemas import AttachmentSelector
from workbench.catalog.models import AgentVersion
from workbench.conversations.models import Conversation, Material
from workbench.errors import DomainError, NotFound
from workbench.issues.models import Issue
from workbench.project_workflows.models import (
    NodeBinding,
    NodeRun,
    NodeSubmission,
    ProjectWorkflow,
    ProjectWorkflowRun,
)
from workbench.project_workflows.setup import get
from workbench.projects.service import get_project
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep

INPUT_KINDS = {"artifact", "material", "attachment", "human_input"}
DECISIONS = {"approve", "accept_with_conditions", "request_changes"}
SKIPPED_BINDING_STATES = {"pending", "cancelled", "blocked"}


def fields(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    return value if isinstance(value, list) else []


def definitions(run):
    return {
        definition["key"]: definition
        for definition in rows(fields(run.snapshot.get("definition")).get("nodes"))
        if isinstance(definition, dict) and isinstance(definition.get("key"), str)
    }


def role_metadata(actor, versions, missing):
    if not actor or not actor.get("agent_version_id"):
        missing.append("role")
        return None
    model = fields(fields(actor.get("agent_config")).get("model"))
    if not model.get("provider"):
        missing.append("model")
    skills = actor.get("skills")
    if not isinstance(skills, list) or any(not fields(skill).get("id") for skill in skills):
        missing.append("skills")
    return {
        "agent_id": actor.get("agent_id"),
        "agent_version_id": actor["agent_version_id"],
        "name": actor.get("agent_name") or actor.get("name"),
        "version": versions.get(actor["agent_version_id"]),
        "model": {
            "provider": model.get("provider"),
            "name": model.get("model") or None,
            "channel_version_id": fields(actor.get("channel")).get("version_id"),
            "driver_version": fields(actor.get("runtime_driver")).get("version"),
        },
        "skills": [
            {
                "id": skill["id"],
                "name": skill.get("name"),
                "content_hash": skill.get("package_hash") or skill.get("content_hash"),
            }
            for skill in rows(skills)
            if fields(skill).get("id")
        ],
    }


def artifact_record(artifact, conversation_id):
    return {
        "id": artifact.id,
        "version": artifact.version,
        "content_hash": artifact.content_hash,
        "title": artifact.title,
        "conversation_id": conversation_id,
    }


def selector_metadata(value):
    if not isinstance(value, dict):
        return None
    try:
        sanitized = {key: value[key] for key in AttachmentSelector.model_fields if key in value}
        return AttachmentSelector.model_validate(sanitized).model_dump(exclude_none=True)
    except ValidationError:
        return None


def binding_metadata(binding, sources, missing):
    source = fields(binding.source)
    kind = source.get("kind")
    if kind not in INPUT_KINDS:
        missing.append("inputs")
        return None
    identity = source.get("id") or binding.artifact_id or binding.submission_id
    location = sources[kind].get(identity, {})
    selector = None
    if kind == "attachment":
        location = sources[kind].get((identity, source.get("version_id")), {})
        selector = selector_metadata(source.get("selector"))
        if not source.get("version_id") or not source.get("representation_id") or selector is None:
            missing.append("inputs")
    if not location:
        missing.append("inputs")
        return {"key": binding.input_key, "kind": kind, "id": None, "unavailable": True}
    return {
        "key": binding.input_key,
        "kind": kind,
        "id": identity,
        "version": source.get("version") or location.get("version"),
        "version_id": source.get("version_id"),
        "representation_id": source.get("representation_id"),
        "conversation_id": location.get("conversation_id"),
        "selector": selector,
        "include_images": source.get("include_images") if kind == "attachment" else None,
        "upstream_node_key": source.get("node_key"),
        "content_hash": binding.content_hash if kind in {"artifact", "attachment"} else None,
    }


def decision_metadata(submission, spec, node, sources, missing):
    data = fields(submission.data) if submission else {}
    if not submission or submission.kind != "decision" or data.get("action") not in DECISIONS:
        if spec.get("kind") == "review" and node.status in {"succeeded", "changes_requested"}:
            missing.append("decision")
        return None
    artifact = sources["artifact"].get(submission.artifact_id)
    if submission.artifact_id and not artifact:
        missing.append("decision")
    return {
        "action": data["action"],
        "created_at": submission.created_at,
        "artifact_id": submission.artifact_id if artifact else None,
        "content_hash": submission.content_hash if artifact else None,
        "version": data.get("reviewed_version") if artifact else None,
        "target_node_key": data.get("target_node_key"),
        "reason_recorded": bool(data.get("note")),
        "unresolved_items": [
            {
                "key": item["key"],
                "reason_recorded": bool(item.get("reason")),
                "next_action_recorded": bool(item.get("next_action"))
                if "next_action" in item
                else None,
            }
            for item in rows(data.get("unresolved_items"))
            if isinstance(fields(item).get("key"), str)
        ],
    }


def keyed_records(db, run_ids):
    nodes = db.scalars(select(NodeRun).where(NodeRun.run_id.in_(run_ids))).all()
    by_run = defaultdict(dict)
    for node in nodes:
        by_run[node.run_id][node.node_key] = node
    bindings = defaultdict(list)
    node_ids = [node.id for node in nodes]
    for row in db.scalars(
        select(NodeBinding)
        .where(NodeBinding.node_run_id.in_(node_ids))
        .order_by(NodeBinding.input_key)
    ):
        bindings[row.node_run_id].append(row)
    submissions = {
        row.node_run_id: row
        for row in db.scalars(
            select(NodeSubmission).where(NodeSubmission.node_run_id.in_(node_ids))
        )
    }
    return by_run, bindings, submissions


def project_tasks(project_id):
    return (
        select(Conversation.id)
        .join(Issue, Issue.id == Conversation.issue_id)
        .where(
            Conversation.project_id == project_id,
            Conversation.kind == "workspace",
            Issue.deleted_at.is_(None),
        )
    )


def select_sources(db, nodes, bindings, submissions, scoped):
    sources = {kind: {} for kind in INPUT_KINDS}
    ids = {kind: set() for kind in INPUT_KINDS}
    output_ids = {node.output_artifact_id for node in nodes if node.output_artifact_id}
    reviewed_ids = {row.artifact_id for row in submissions.values() if row.artifact_id}
    for entries in bindings.values():
        for row in entries:
            source = fields(row.source)
            kind = source.get("kind")
            if kind not in ids:
                continue
            identity = (
                source.get("version_id")
                if kind == "attachment"
                else source.get("id") or row.artifact_id or row.submission_id
            )
            if identity:
                ids[kind].add(identity)

    producers = {}
    for artifact, conversation_id, actor, agent_version_id in db.execute(
        select(Artifact, IssueRun.conversation_id, AgentRun.snapshot, AgentRun.agent_version_id)
        .join(IssueRun, IssueRun.id == Artifact.issue_run_id)
        .join(RunStep, RunStep.id == Artifact.producer_step_id)
        .outerjoin(
            AgentRun, (AgentRun.issue_run_id == IssueRun.id) & (AgentRun.slot == RunStep.slot)
        )
        .where(
            Artifact.id.in_(ids["artifact"] | output_ids | reviewed_ids),
            IssueRun.conversation_id.in_(scoped),
        )
    ):
        sources["artifact"][artifact.id] = artifact_record(artifact, conversation_id)
        if artifact.id in output_ids and agent_version_id:
            producers[artifact.id] = {**fields(actor), "agent_version_id": agent_version_id}

    for identity, conversation_id in db.execute(
        select(Material.id, Material.conversation_id).where(
            Material.id.in_(ids["material"]), Material.conversation_id.in_(scoped)
        )
    ):
        sources["material"][identity] = {"conversation_id": conversation_id}
    for attachment_id, version_id, version, conversation_id in db.execute(
        select(
            Attachment.id,
            AttachmentVersion.id,
            AttachmentVersion.version,
            Attachment.conversation_id,
        )
        .join(AttachmentVersion, AttachmentVersion.attachment_id == Attachment.id)
        .where(AttachmentVersion.id.in_(ids["attachment"]), Attachment.conversation_id.in_(scoped))
    ):
        sources["attachment"][(attachment_id, version_id)] = {
            "conversation_id": conversation_id,
            "version": version,
        }
    for submission_id, conversation_id in db.execute(
        select(NodeSubmission.id, NodeRun.conversation_id)
        .join(NodeRun, NodeRun.id == NodeSubmission.node_run_id)
        .where(NodeSubmission.id.in_(ids["human_input"]), NodeRun.conversation_id.in_(scoped))
    ):
        sources["human_input"][submission_id] = {"conversation_id": conversation_id}
    return sources, producers


def unavailable_node(status, conversation_id, actor, missing):
    return {
        "status": status,
        "conversation_id": conversation_id,
        "execution_id": None,
        "role": actor,
        "producer": None,
        "inputs": [],
        "outputs": [],
        "human_input": None,
        "decision": None,
        "unresolved": None,
        "unavailable": missing,
    }


def node_report(spec, node, frozen, bindings, submission, sources, producers, versions):
    missing = []
    actor = (
        role_metadata(fields(frozen.get("actor")), versions, missing)
        if spec.get("kind") == "agent"
        else None
    )
    if not node:
        return unavailable_node(None, frozen.get("conversation_id"), actor, ["node", *missing])
    inputs = [
        value for binding in bindings if (value := binding_metadata(binding, sources, missing))
    ]
    if node.status not in SKIPPED_BINDING_STATES and set(fields(spec.get("inputs"))) - {
        entry["key"] for entry in inputs
    }:
        missing.append("inputs")
    output = sources["artifact"].get(node.output_artifact_id)
    producer = None
    if output:
        details = []
        producer = role_metadata(producers.get(output["id"]), versions, details)
        missing.extend("producer" if value == "role" else "producer_" + value for value in details)
    elif node.output_artifact_id or (spec.get("kind") == "agent" and node.status == "succeeded"):
        missing.append("outputs")
    decision = decision_metadata(submission, spec, node, sources, missing)
    human_input = None
    if submission and submission.kind == "input":
        human_input = {
            "id": submission.id,
            "created_at": submission.created_at,
            "field_count": len(fields(fields(submission.data).get("values"))),
        }
    elif spec.get("kind") == "human_input" and node.status == "succeeded":
        missing.append("human_input")
    reason = fields(node.reason)
    return {
        "status": node.status,
        "conversation_id": node.conversation_id,
        "execution_id": node.execution_id,
        "role": actor,
        "producer": producer,
        "inputs": inputs,
        "outputs": [output] if output else [],
        "human_input": human_input,
        "decision": decision,
        "unresolved": {"code": reason.get("code"), "reason_recorded": bool(reason.get("message"))}
        if reason
        else None,
        "unavailable": sorted(set(missing)),
    }


def decision_signature(submission):
    if not submission or submission.kind != "decision":
        return None
    return {
        key: fields(submission.data).get(key)
        for key in ("action", "note", "unresolved_items", "target_node_key")
    }


def step_changes(before, after, signatures):
    if not before:
        return "added", []
    if not after:
        return "removed", []
    unavailable = set(before["unavailable"]) | set(after["unavailable"])
    if unavailable & {"node", "scope"}:
        return "unknown", []
    comparable = (
        "status",
        "conversation_id",
        "role",
        "producer",
        "inputs",
        "outputs",
        "unresolved",
    )
    unobservable = {
        "role"
        if field in {"model", "skills"}
        else "producer"
        if field in {"producer_model", "producer_skills"}
        else field
        for field in unavailable
    }
    if "inputs" in unavailable:
        unobservable.add("input_content")
    changed = [key for key in comparable if key not in unobservable and before[key] != after[key]]
    for key, (left, right) in signatures.items():
        if key not in unobservable and left != right:
            changed.append(key)
    if changed:
        return "changed", changed
    return ("unknown" if unavailable else "unchanged"), []


def output_content_change(before, after):
    sides = [value or {} for value in (before, after)]
    if any({"node", "scope", "outputs"} & set(side.get("unavailable", [])) for side in sides):
        return "unknown"
    digests = [[output.get("content_hash") for output in side.get("outputs", [])] for side in sides]
    left, right = digests
    if any(None in side for side in digests):
        return "unknown"
    if not left or not right:
        return "removed" if left else "added" if right else "none"
    return "same" if left == right else "changed"


def run_header(run):
    return {
        "id": run.id,
        "status": run.status,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "snapshot_hash": run.snapshot_hash,
    }


def compare(db, identity, against):
    after = get(db, ProjectWorkflowRun, identity)
    flow = get(db, ProjectWorkflow, after.project_workflow_id)
    get_project(db, flow.project_id)
    before = db.scalar(
        select(ProjectWorkflowRun).filter_by(id=against, project_workflow_id=flow.id)
    )
    if not before:
        raise NotFound("工作流运行")
    if before.id == after.id:
        raise DomainError("comparison_same_run", "请选择两次不同的运行进行比较", 409)
    if before.finished_at is None or after.finished_at is None:
        raise DomainError("comparison_run_active", "两次运行均结束后才能比较", 409)

    runs = (before, after)
    snapshots = [fields(run.snapshot.get("nodes")) for run in runs]
    specs = [definitions(run) for run in runs]
    by_run, bindings, submissions = keyed_records(db, [run.id for run in runs])
    nodes = [node for entries in by_run.values() for node in entries.values()]
    scoped = project_tasks(flow.project_id)
    known_tasks = set(
        db.scalars(
            scoped.where(
                Conversation.id.in_(
                    {node.conversation_id for node in nodes}
                    | {
                        fields(value).get("conversation_id")
                        for snapshot in snapshots
                        for value in snapshot.values()
                    }
                )
            )
        )
    )
    sources, producers = select_sources(db, nodes, bindings, submissions, scoped)
    actors = [
        fields(fields(value).get("actor")) for snapshot in snapshots for value in snapshot.values()
    ]
    version_ids = {
        actor["agent_version_id"]
        for actor in [*actors, *producers.values()]
        if actor.get("agent_version_id")
    }
    versions = dict(
        db.execute(
            select(AgentVersion.id, AgentVersion.version).where(AgentVersion.id.in_(version_ids))
        ).all()
    )
    report = []
    keys = dict.fromkeys(
        [*specs[1], *specs[0], *snapshots[1], *snapshots[0], *by_run[after.id], *by_run[before.id]]
    )
    for key in keys:
        sides, decisions, inputs, human_inputs = [], [], [], []
        for run, run_specs, snapshot in zip(runs, specs, snapshots, strict=True):
            spec = run_specs.get(key, {})
            node = by_run[run.id].get(key)
            frozen = fields(snapshot.get(key))
            attached = bindings.get(node.id, []) if node else []
            submission = submissions.get(node.id) if node else None
            conversation_id = node.conversation_id if node else frozen.get("conversation_id")
            if (node or frozen) and conversation_id not in known_tasks:
                sides.append(unavailable_node(node.status if node else None, None, None, ["scope"]))
                decisions.append(None)
                inputs.append([])
                human_inputs.append(None)
                continue
            side = (
                node_report(spec, node, frozen, attached, submission, sources, producers, versions)
                if spec or node or frozen
                else None
            )
            sides.append(side)
            decisions.append(decision_signature(submission))
            inputs.append(sorted((entry.input_key, entry.content_hash) for entry in attached))
            human_inputs.append(
                submission.content_hash if submission and submission.kind == "input" else None
            )
        old, new = sides
        title = specs[1].get(key) or specs[0].get(key) or {}
        change, changed = step_changes(
            old,
            new,
            {"decision": decisions, "input_content": inputs, "human_input": human_inputs},
        )
        report.append(
            {
                "key": key,
                "title": title.get("title") or key,
                "kind": title.get("kind"),
                "change": change,
                "changed_fields": changed,
                "output_content_change": output_content_change(old, new),
                "before": old,
                "after": new,
            }
        )
    return {
        "workflow_id": flow.id,
        "before": run_header(before),
        "after": run_header(after),
        "steps": report,
    }
