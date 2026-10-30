"""Freeze exact artifact versions on the first call, including legacy retry inputs."""

from sqlalchemy import select

from workbench.errors import DomainError
from workbench.runtime.delivery_publication import current_artifact
from workbench.runtime.models import Artifact, StepAttempt


def pinned_upstream(session, step, sources):
    bindings = step.input_bindings.get("upstream", {})
    if step.input_bindings.get("frozen"):
        return bindings
    first = session.scalar(
        select(StepAttempt)
        .where(StepAttempt.step_id == step.id)
        .order_by(StepAttempt.number)
        .limit(1)
    )
    if first:
        historical = {
            session.get(Artifact, i).producer_step_id: i
            for i in first.request.get("input_ids", [])
            if session.get(Artifact, i)
        }
        return {
            key: historical[source.id] for key, source in sources.items() if source.id in historical
        }
    return {
        key: artifact.id
        for key, source in sources.items()
        if (artifact := current_artifact(session, source.id)) is not None
    }


def read_upstream(session, step, sources):
    bindings = pinned_upstream(session, step, sources)
    for key, source in sources.items():
        if source.phase != "gate" and key not in bindings:
            raise DomainError(
                "delivery_input_missing", "必要上游没有正式成果，不能将回执视为完整输入"
            )
    return {key: identity for key, identity in bindings.items() if key in sources}
