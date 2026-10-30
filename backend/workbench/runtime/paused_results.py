"""A terminal, paused answer may be published on explicit resume, never while paused."""

from sqlalchemy import select

from workbench.runtime.models import StepAttempt
from workbench.runtime.results import ModelResult


def ready_result(session, step, request):
    previous = session.scalar(
        select(StepAttempt)
        .where(StepAttempt.step_id == step.id, StepAttempt.status == "interrupted")
        .order_by(StepAttempt.number.desc())
        .limit(1)
    )
    completion = previous.tool_response.get("completed_result") if previous else None
    if not completion or not previous.response:
        return None
    if any(
        previous.request.get(k) != request.get(k)
        for k in ("agent_version_id", "skill_ids", "input_ids", "case_ids", "step_input_bindings")
    ):
        return None
    return (
        previous.id,
        previous.request,
        ModelResult(
            previous.response,
            previous.usage,
            completion["provider"],
            diagnostics=completion.get("diagnostics", {}),
        ),
    )
