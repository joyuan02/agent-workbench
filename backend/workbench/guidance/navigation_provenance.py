"""Bind navigation receipts to immutable deliveries using persisted source identities."""

from sqlalchemy import select

from workbench.capabilities.models import CapabilityOperation
from workbench.conversations.models import Message
from workbench.runtime.models import Artifact, IssueRun, StepAttempt


def _source_operations(attempt, operations):
    if attempt is None or not isinstance(attempt.request, dict):
        return set()
    sources = attempt.request.get("context_sources", {})
    sources = sources if isinstance(sources, dict) else {}
    output = attempt.tool_response if isinstance(attempt.tool_response, dict) else {}
    calls = output.get("tool_calls", [])
    calls = calls if isinstance(calls, list) else []
    own_calls = {
        call.get("id")
        for call in calls
        if isinstance(call, dict)
        and call.get("name") == "cap_platform_navigate"
        and isinstance(call.get("id"), str)
    }
    identities = set()
    for operation in operations:
        if operation.step_id != attempt.step_id:
            continue
        if operation.attempt_id == attempt.id and operation.call_id in own_calls:
            identities.add(operation.id)
            continue
        identity = "capability:" + operation.id
        source = sources.get(identity)
        if (
            isinstance(source, dict)
            and source.get("id") == identity
            and source.get("kind") == "capability"
            and source.get("operation_id") == operation.id
            and source.get("run_id") == operation.issue_run_id
            and source.get("step_id") == operation.step_id
            and operation.content_hash
            and source.get("hash") == operation.content_hash
        ):
            identities.add(operation.id)
    return identities


def _delivery_operations(validation, attempts, operations):
    if not isinstance(validation, dict):
        return set()
    # A published draft keeps its earlier body source while navigation comes from
    # the actual publishing call's replayed receipts. Neither is inferred by time.
    source = validation.get("publication_attempt_id", validation.get("source_attempt_id"))
    if not isinstance(source, str):
        return set()
    verified = _source_operations(attempts.get(source), operations)
    if "navigation_operation_ids" not in validation:
        # Old deliveries already retain an immutable attempt and frozen source manifest.
        return verified
    declared = validation["navigation_operation_ids"]
    if not isinstance(declared, list):
        return set()
    return verified.intersection(identity for identity in declared if isinstance(identity, str))


def operation_ids_for_delivery(session, run, step, provenance):
    """Freeze receipt identity without inferring links from timing or role names."""
    operations = list(
        session.scalars(
            select(CapabilityOperation).where(
                CapabilityOperation.issue_run_id == run.id,
                CapabilityOperation.step_id == step.id,
                CapabilityOperation.capability_id == "platform_navigate",
                CapabilityOperation.status == "applied",
            )
        )
    )
    if not operations:
        return []
    attempts = {
        attempt.id: attempt
        for attempt in session.scalars(select(StepAttempt).where(StepAttempt.step_id == step.id))
    }
    selected = _delivery_operations(provenance, attempts, operations)
    for artifact in session.scalars(
        select(Artifact).where(
            Artifact.issue_run_id == run.id, Artifact.producer_step_id == step.id
        )
    ):
        selected.difference_update(_delivery_operations(artifact.validation, attempts, operations))
    return [operation.id for operation in operations if operation.id in selected]


def message_ids_for_operations(session, run_id, operations):
    """An operation belongs to one published version; uncertain history stays unbound."""
    run = session.get(IssueRun, run_id)
    if not run or not run.conversation_id:
        return {}
    navigation = [
        operation
        for operation in operations
        if operation.capability_id == "platform_navigate" and operation.status == "applied"
    ]
    if not navigation:
        return {}
    artifacts = list(
        session.scalars(
            select(Artifact)
            .where(Artifact.issue_run_id == run.id)
            .order_by(Artifact.version, Artifact.id)
        )
    )
    attempts = {
        attempt.id: attempt
        for attempt in session.scalars(
            select(StepAttempt).where(
                StepAttempt.step_id.in_({operation.step_id for operation in navigation})
            )
        )
    }
    replies = {}
    for message_id, artifact_id, step_id in session.execute(
        select(Message.id, Message.artifact_id, Message.step_id).where(
            Message.conversation_id == run.conversation_id,
            Message.role == "assistant",
            Message.artifact_id.in_([artifact.id for artifact in artifacts]),
        )
    ):
        replies.setdefault(artifact_id, []).append((message_id, step_id))
    bindings = {}
    claimed = set()
    for artifact in artifacts:
        scoped = [
            operation for operation in navigation if operation.step_id == artifact.producer_step_id
        ]
        selected = _delivery_operations(artifact.validation, attempts, scoped) - claimed
        claimed.update(selected)
        messages = replies.get(artifact.id, [])
        if len(messages) == 1 and messages[0][1] == artifact.producer_step_id:
            bindings.update((identity, messages[0][0]) for identity in selected)
    return bindings
