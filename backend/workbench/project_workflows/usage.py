"""Report measured work and frozen handoffs from a single project workflow run."""

from collections import Counter, defaultdict
from math import isfinite

from sqlalchemy import select

from workbench.attachments.models import AttachmentVersion
from workbench.common import now
from workbench.conversations.models import ConversationExecution
from workbench.project_workflows.models import NodeBinding, NodeRun, WorkflowEvent
from workbench.runtime.models import Artifact, IssueRun, RunStep, StepAttempt
from workbench.runtime.stream_models import StreamDraft
from workbench.runtime.usage import FIELDS, normalized

HUMAN_WAITING = {"awaiting_input", "awaiting_review"}
INPUT_KINDS = {"artifact", "material", "attachment", "human_input"}


def metric(samples):
    known = [sample for sample in samples if sample is not None]
    missing = len(samples) - len(known)
    measured = sum(known) if known else None
    return {
        "status": ("partial" if missing else "observed") if known else "missing",
        "value": measured if not missing else None,
        "observed_sum": measured,
        "observed_attempts": len(known),
        "missing_attempts": missing,
    }


def _seconds(start, end):
    if (
        type(start) in (int, float)
        and type(end) in (int, float)
        and isfinite(start)
        and isfinite(end)
        and end >= start
    ):
        return round(end - start, 3)
    return None


def _active(issue, clock):
    value = issue.active_elapsed_seconds
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        return None
    if issue.status in {"running", "pause_requested", "cancel_requested"}:
        if issue.last_active_at is None or issue.lease_expires_at is None:
            return None
        live = _seconds(issue.last_active_at, min(clock, issue.lease_expires_at))
        return round(value + live, 3) if live is not None else None
    return round(value, 3)


def _statements(db, run):
    execution_links = (
        select(NodeRun.id.label("node_id"), IssueRun.id.label("issue_id"))
        .join(ConversationExecution, ConversationExecution.id == NodeRun.execution_id)
        .join(
            IssueRun,
            (IssueRun.workflow_run_id == ConversationExecution.workflow_id)
            & (IssueRun.conversation_id == NodeRun.conversation_id),
        )
        .where(NodeRun.run_id == run.id)
        .subquery()
    )
    issues = defaultdict(dict)
    for issue in db.execute(
        select(
            execution_links.c.node_id,
            IssueRun.id,
            IssueRun.status,
            IssueRun.active_elapsed_seconds,
            IssueRun.last_active_at,
            IssueRun.lease_expires_at,
        )
        .select_from(execution_links)
        .join(IssueRun, IssueRun.id == execution_links.c.issue_id)
    ):
        issues[issue.node_id][issue.id] = issue

    attempts = defaultdict(dict)
    for row in db.execute(
        select(
            execution_links.c.node_id,
            StepAttempt.id,
            StepAttempt.status,
            StepAttempt.usage,
            StepAttempt.started_at,
            StepAttempt.finished_at,
            StepAttempt.request["context_manifest"].label("manifest"),
            StepAttempt.request["model_spec"]["provider"].as_string().label("provider"),
            StepAttempt.tool_response["diagnostics"].label("diagnostics"),
            StreamDraft.metrics.label("stream"),
        )
        .select_from(execution_links)
        .join(RunStep, RunStep.issue_run_id == execution_links.c.issue_id)
        .join(StepAttempt, StepAttempt.step_id == RunStep.id)
        .outerjoin(StreamDraft, StreamDraft.attempt_id == StepAttempt.id)
    ):
        attempts[row.node_id][row.id] = row
    return issues, attempts


def _attempt_metrics(attempts):
    used = [attempt for attempt in attempts if attempt.status != "not_sent"]
    usage = [normalized(attempt.usage or {}) for attempt in used]
    return {
        "attempts": len(used),
        "failed_attempts": sum(row.status in ("failed", "unknown", "interrupted") for row in used),
        "not_sent_attempts": len(attempts) - len(used),
        "tool_rounds": sum(row.status == "tool_calls" for row in used),
        "tokens": {field: metric([counts[field] for counts in usage]) for field in FIELDS},
        "attempt_duration_seconds": metric(
            [_seconds(row.started_at, row.finished_at) for row in used]
        ),
    }


def _union_duration(intervals):
    end = None
    total = 0
    for left, right in sorted(intervals):
        accounted_start = max(left, end) if end is not None else left
        if right > accounted_start:
            total += right - accounted_start
        end = max(accounted_start, right)
    return round(total, 3)


def _node_events(db, run):
    return list(
        db.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.run_id == run.id, WorkflowEvent.kind == "node_status")
            .order_by(WorkflowEvent.id)
        )
    )


def _timestamp(run, end, event):
    return max(run.created_at, min(end, event.created_at))


def _human_wait(events, run, manual, end):
    starts = {}
    intervals = []
    seen = set()
    for event in events:
        key = event.node_key
        if key not in manual:
            continue
        at = _timestamp(run, end, event)
        if event.data.get("status") in HUMAN_WAITING:
            starts.setdefault(key, at)
            seen.add(key)
        elif key in starts:
            intervals.append((starts.pop(key), at))
    intervals.extend((start, end) for key, start in starts.items() if manual[key] in HUMAN_WAITING)
    missing = {
        key
        for key, status in manual.items()
        if key not in seen
        and (
            status in HUMAN_WAITING | {"succeeded", "changes_requested"}
            or status == "cancelled"
            and not events
        )
    }
    missing.update(key for key in starts if manual[key] not in HUMAN_WAITING)
    duration = _union_duration(intervals)
    return metric(([duration] if not missing or intervals else []) + [None] * len(missing))


def _upstream_wait(events, run, definitions, nodes, end):
    status = {node.node_key: node.status for node in nodes}
    succeeded, cancelled = {}, {}
    for event in events:
        state = event.data.get("status")
        if state == "succeeded":
            succeeded.setdefault(event.node_key, _timestamp(run, end, event))
        if state == "cancelled":
            cancelled.setdefault(event.node_key, _timestamp(run, end, event))
    intervals = []
    missing = []
    for node in nodes:
        parents = definitions.get(node.node_key, {}).get("depends_on", [])
        if not parents:
            continue
        completed = [succeeded[key] for key in parents if key in succeeded]
        unresolved = set(parents) - succeeded.keys()
        if not unresolved:
            until = min(max(completed), cancelled.get(node.node_key, end))
        elif any(key not in status or status[key] == "succeeded" for key in unresolved):
            missing.append(None)
            continue
        elif node.status in {"pending", "cancelled"} or (
            node.status == "blocked" and (node.reason or {}).get("code") == "upstream_failed"
        ):
            if node.status == "cancelled" and node.node_key not in cancelled:
                missing.append(None)
                continue
            until = cancelled.get(node.node_key, end)
        else:
            missing.append(None)
            continue
        intervals.append((run.created_at, until))
    return metric(([_union_duration(intervals)] if intervals or not missing else []) + missing)


def _scope_key(binding):
    # The binding hash includes the frozen selector. Keep it internal so the
    # aggregate never returns workbook/tab names, text, or small human-value hashes.
    return binding.content_hash if binding.source.get("kind") == "attachment" else None


def _observed_context(attempt):
    if attempt.status == "not_sent" or attempt.provider == "demo":
        return None
    for confirmation in (attempt.stream or {}, attempt.diagnostics or {}):
        if confirmation.get("input_submitted") is True:
            return attempt.manifest
    if attempt.status in {"succeeded", "tool_calls"} and any(
        val is not None for val in normalized(attempt.usage or {}).values()
    ):
        return attempt.manifest
    return None


def _observed_input(manifest, binding):
    if not isinstance(manifest, dict):
        return False
    source = binding.source
    loaded = manifest.get("loaded") or {}
    if source["kind"] != "attachment":
        return source["id"] in (*loaded.get("reference_ids", []), *loaded.get("artifact_ids", []))
    identity = f"attachment:{source.get('version_id')}:{source.get('representation_id')}"
    exact_scope = any(
        row.get("id") == identity and (row.get("selector") or {}) == (source.get("selector") or {})
        for row in manifest.get("sources", [])
    )
    return exact_scope and (
        any(row.get("source_id") == identity for row in loaded.get("attachments", []))
        or bool((manifest.get("reads") or {}).get(identity))
    )


def _handoffs(db, run, nodes, attempts):
    by_id = {node.id: node.node_key for node in nodes}
    bound = db.execute(
        select(
            NodeBinding,
            Artifact.version.label("artifact_version"),
            AttachmentVersion.version.label("attachment_version"),
        )
        .join(NodeRun, NodeRun.id == NodeBinding.node_run_id)
        .outerjoin(Artifact, Artifact.id == NodeBinding.artifact_id)
        .outerjoin(
            AttachmentVersion, AttachmentVersion.id == NodeBinding.source["version_id"].as_string()
        )
        .where(NodeRun.run_id == run.id)
        .order_by(NodeBinding.input_key, NodeBinding.id)
    )
    contexts = {
        node.id: [
            manifest
            for attempt in attempts.get(node.id, {}).values()
            if (manifest := _observed_context(attempt)) is not None
        ]
        for node in nodes
    }
    edges = {}
    sources = Counter()
    count = 0
    for binding, artifact_version, attachment_version in bound:
        source = binding.source
        if source.get("kind") not in INPUT_KINDS or not isinstance(source.get("id"), str):
            continue
        # The current runtime writes the artifact version only for upstream
        # bindings. Its immutable artifact ID remains the identity for static inputs.
        source_key = (
            source["kind"],
            source["id"],
            source.get("version_id"),
            source.get("representation_id"),
            _scope_key(binding),
        )
        edge_key = (binding.node_run_id, *source_key)
        count += 1
        if edge_key not in edges:
            sources[source_key] += 1
            observed = sum(
                _observed_input(context, binding) for context in contexts[binding.node_run_id]
            )
            edges[edge_key] = {
                "target_node_key": by_id[binding.node_run_id],
                "upstream_node_key": by_id.get(binding.upstream_node_id),
                "kind": source["kind"],
                "source_id": source["id"],
                "version_id": source.get("version_id"),
                "version_number": artifact_version
                if artifact_version is not None
                else attachment_version,
                "representation_id": source.get("representation_id"),
                "input_keys": [],
                "observed_attempts": observed,
                "status": "observed" if observed else "bound",
            }
        if not edges[edge_key]["upstream_node_key"]:
            edges[edge_key]["upstream_node_key"] = by_id.get(binding.upstream_node_id)
        edges[edge_key]["input_keys"].append(binding.input_key)
    rows = sorted(edges.values(), key=lambda edge: (edge["target_node_key"], edge["input_keys"][0]))
    return {
        "bindings": count,
        "unique_edges": len(rows),
        "repeated_bindings": count - len(rows),
        "repeated_source_uses": sum(n - 1 for n in sources.values()),
        "observed_edges": sum(edge["status"] == "observed" for edge in rows),
        "edges": rows,
    }


def summarize(db, run):
    clock = now()
    end = run.finished_at if run.finished_at is not None else clock
    definitions = {node["key"]: node for node in run.snapshot["definition"]["nodes"]}
    nodes = list(
        db.scalars(select(NodeRun).where(NodeRun.run_id == run.id).order_by(NodeRun.node_key))
    )
    issues, attempts = _statements(db, run)
    active = defaultdict(list)
    for node in nodes:
        underlying = issues.get(node.id, {})
        active[node.id].extend(_active(issue, end) for issue in underlying.values())
        if node.execution_id and not underlying and node.status not in {"queued", "cancelled"}:
            active[node.id].append(None)
    all_attempts = {attempt.id: attempt for rows in attempts.values() for attempt in rows.values()}
    manual = {
        node.node_key: node.status
        for node in nodes
        if definitions.get(node.node_key, {}).get("kind") in {"human_input", "review"}
    }
    events = _node_events(db, run)
    return {
        "run_id": run.id,
        "summarized_at": clock,
        "totals": {
            **_attempt_metrics(list(all_attempts.values())),
            "reused_steps": sum(node.reused_from_node_run_id is not None for node in nodes),
            "elapsed_seconds": metric([_seconds(run.created_at, end)]),
            "active_seconds": metric([item for values in active.values() for item in values]),
            "human_wait_seconds": _human_wait(events, run, manual, end),
            "upstream_wait_seconds": _upstream_wait(events, run, definitions, nodes, end),
        },
        "nodes": [
            {
                "node_key": node.node_key,
                "reused": node.reused_from_node_run_id is not None,
                **_attempt_metrics(list(attempts.get(node.id, {}).values())),
                "active_seconds": metric(active[node.id]),
            }
            for node in nodes
        ],
        "handoffs": _handoffs(db, run, nodes, attempts),
    }
