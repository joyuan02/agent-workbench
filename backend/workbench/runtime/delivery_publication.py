"""Atomically publish the same immutable body to messages, artifacts and successors."""

from sqlalchemy import select

from workbench.conversations.publication import publish_reply
from workbench.runtime.artifacts import describe_artifact
from workbench.runtime.delivery_checks import validate_body, validate_requirements
from workbench.runtime.models import Artifact
from workbench.runtime.service import emit


def current_artifact(session, step_id):
    return session.scalar(
        select(Artifact).where(Artifact.producer_step_id == step_id, Artifact.is_current.is_(True))
    )


def publish_delivery(
    session, store, run, step, content, *, provider, input_ids, provenance=None, previous=None
):
    if step.phase != "gate":
        validate_body(content, run.manifest.get("config", {}).get("goal", ""))
    actor = next(
        (p for p in run.manifest.get("participants", []) if p.get("slot") == step.slot), {}
    )
    definition = next((s for s in run.manifest.get("steps", []) if s["key"] == step.key), {})
    actor = definition.get("actor_snapshot") or actor
    if step.phase != "gate":
        validate_requirements(content, actor.get("agent_config", {}).get("output_requirements", []))
    from workbench.runtime.verification import check_delivery

    verification = (
        check_delivery(content, actor.get("agent_config", {}).get("delivery_checks", []))
        if step.phase != "gate"
        else {"status": "not_configured"}
    )
    digest, key = store.write(content)
    from workbench.resources.evidence import validate_citations
    from workbench.resources.scopes import check_cases

    check_cases(session, run, actor.get("agent_id"))
    if step.phase != "gate":
        from workbench.resources.web_accounting import require_research_result

        require_research_result(session, run, step, content)
    try:
        citations = (
            validate_citations(session, run, step, content, input_ids)
            if step.phase != "gate"
            else []
        )
    except Exception as exc:
        from workbench.errors import DomainError
        from workbench.resources.web_accounting import modern_research

        if (
            isinstance(exc, DomainError)
            and exc.code == "evidence_required"
            and modern_research(run)
        ):
            raise DomainError(
                "web_verification_incomplete", exc.message, details={"partial_response": content}
            ) from None
        raise
    if previous:
        previous.is_current = False
        session.flush()
    from workbench.guidance.navigation_provenance import operation_ids_for_delivery

    provenance = dict(provenance or {})
    provenance["navigation_operation_ids"] = operation_ids_for_delivery(
        session, run, step, provenance
    )
    slot = "result" if step.is_final else step.key
    if run.status == "cancel_requested":
        slot = "interrupted-" + step.key
    artifact = Artifact(
        issue_run_id=run.id,
        producer_step_id=step.id,
        title=f"{run.manifest['title']} · {next((p['name'] for p in run.manifest.get('participants', []) if p.get('slot') == step.slot), step.phase)}",
        version=previous.version + 1 if previous else 1,
        is_current=True,
        supersedes_id=previous.id if previous else None,
        output_slot=slot,
        content_hash=digest,
        storage_key=key,
        input_refs=input_ids,
        validation={
            "web_citations": citations,
            "nonempty": True,
            "hash_verified": True,
            "scope": "delivery_structure",
            "provider": provider,
            "semantic_review": "not_verified",
            "delivery_status": "submitted",
            "verification": verification,
            "human_review": "pending",
            **provenance,
        },
    )
    session.add(artifact)
    session.flush()
    publish_reply(session, run, step, artifact, content)
    emit(
        session,
        run.workflow_run_id,
        run.id,
        "artifact_published",
        artifact_id=artifact.id,
        step=step.key,
        version=artifact.version,
        output_slot=slot,
    )
    return artifact


def input_staleness(session, artifact):
    old, visited, pending = [], {artifact.id}, list(artifact.input_refs)
    while pending:
        identity = pending.pop()
        if identity in visited:
            continue
        visited.add(identity)
        source = session.get(Artifact, identity)
        if source:
            pending.extend(source.input_refs)
        if source and not source.is_current:
            latest = current_artifact(session, source.producer_step_id)
            old.append(
                {
                    "artifact_id": source.id,
                    "version": source.version,
                    "latest_id": latest.id if latest else None,
                    "latest_version": latest.version if latest else None,
                }
            )
    return old


def describe_delivery(session, artifact, store, *, content=False):
    return {
        **describe_artifact(artifact, store.read(artifact) if content else None),
        "stale_inputs": input_staleness(session, artifact),
    }
