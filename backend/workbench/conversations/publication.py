"""Exactly one visible reply per committed artifact version; no dispatch from model text."""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.conversations.models import Message
from workbench.errors import DomainError
from workbench.runtime.models import Artifact, IssueRun, RunStep, StepAttempt
from workbench.runtime.service import emit


def gate_result(content: str) -> dict:
    try:
        result = json.loads(content)
    except (ValueError, TypeError):
        raise DomainError("invalid_gate", "条件判断未返回有效 JSON，接力已停止") from None
    if (
        not isinstance(result, dict)
        or type(result.get("proceed")) is not bool
        or not isinstance(result.get("reason"), str)
    ):
        raise DomainError("invalid_gate", "条件判断缺少 proceed 布尔值或 reason，接力已停止")
    return result


def should_skip(session: Session, run: IssueRun, step: RunStep) -> bool:
    if not run.manifest.get("conversation"):
        return False
    definitions = {s["key"]: s for s in run.manifest["steps"]}
    for key in set(step.input_step_keys) | set(definitions[step.key].get("depends_on", [])):
        source = session.scalar(
            select(RunStep).where(RunStep.issue_run_id == run.id, RunStep.key == key)
        )
        if source.status == "skipped":
            return True
    gate_key = definitions[step.key].get("gate_key")
    if not gate_key:
        return False
    gate = session.scalar(
        select(RunStep).where(
            RunStep.issue_run_id == run.id, RunStep.key == gate_key, RunStep.status == "succeeded"
        )
    )
    if gate is None:
        raise DomainError("phase_barrier", "条件尚未完成")
    attempt = session.scalar(
        select(StepAttempt)
        .where(StepAttempt.step_id == gate.id, StepAttempt.status == "succeeded")
        .order_by(StepAttempt.number.desc())
    )
    return not gate_result(attempt.response)["proceed"]


def publish_reply(
    session: Session, run: IssueRun, step: RunStep, artifact: Artifact, content: str
) -> None:
    if run.manifest.get("comparison_id") and not run.conversation_id:
        return
    if not run.manifest.get("conversation"):
        return
    if step.phase == "gate":
        emit(
            session,
            run.workflow_run_id,
            run.id,
            "condition_checked",
            step=step.key,
            **gate_result(content),
        )
        return
    actor = next(p for p in run.manifest["participants"] if p["slot"] == step.slot)
    session.add(
        Message(
            conversation_id=run.conversation_id,
            role="assistant",
            member_id=actor["member_id"],
            author_name=actor["name"],
            content=content,
            references=[],
            case_ids=[c["id"] for c in run.manifest.get("inputs", {}).get("cases", [])],
            artifact_id=artifact.id,
            step_id=step.id,
        )
    )
