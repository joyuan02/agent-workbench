"""Owner-reviewed restoration creates a new version; old inputs stay immutable."""

from sqlalchemy import or_, select

from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.errors import Conflict, NotFound
from workbench.issues.identity import assert_available
from workbench.issues.service import lock_graph
from workbench.permissions.policy import write_audit
from workbench.runtime.delivery_checks import receipt_only
from workbench.runtime.delivery_models import DeliveryCommand, EvidenceAnnotation
from workbench.runtime.delivery_publication import (
    current_artifact,
    describe_delivery,
    publish_delivery,
)
from workbench.runtime.drafts import PUBLISH
from workbench.runtime.models import ACTIVE_STATUSES, Artifact, IssueRun, RunStep, StepAttempt


def step_history(session, step_id, store):
    step = session.get(RunStep, step_id)
    if not step:
        raise NotFound("执行步骤")
    attempts = list(
        session.scalars(
            select(StepAttempt).where(StepAttempt.step_id == step.id).order_by(StepAttempt.number)
        )
    )
    versions = list(
        session.scalars(
            select(Artifact)
            .where(Artifact.producer_step_id == step.id)
            .order_by(Artifact.version.desc())
        )
    )
    return {
        "step_id": step.id,
        "versions": [describe_delivery(session, a, store, content=True) for a in versions],
        "drafts": [
            {
                "attempt_id": a.id,
                "number": a.number,
                "status": a.status,
                "created_at": a.started_at,
                "content": a.response or "",
                "publishable": a.status in ("tool_calls", "succeeded")
                and bool(a.response and a.response.strip())
                and not receipt_only(a.response)
                and not PUBLISH.fullmatch(a.response),
            }
            for a in attempts
            if a.response
        ],
        "input_bindings": step.input_bindings,
    }


def restore_draft(session, step_id, data, key, store):
    lock_graph(session)
    digest = fingerprint(data.model_dump())
    prior = session.scalar(
        select(DeliveryCommand).where(
            DeliveryCommand.step_id == step_id, DeliveryCommand.request_key == key
        )
    )
    if prior:
        if prior.request_hash != digest:
            raise Conflict("同一操作标识不能用于不同正文")
        return session.get(Artifact, prior.artifact_id)
    step = session.get(RunStep, step_id)
    if not step:
        raise NotFound("执行步骤")
    run = session.get(IssueRun, step.issue_run_id)
    item = (
        session.get(Conversation, run.conversation_id)
        if run.conversation_id
        else session.scalar(select(Conversation).where(Conversation.issue_id == run.issue_id))
    )
    if item:
        assert_available(session, item)
    active = session.scalar(
        select(IssueRun.id)
        .where(
            IssueRun.status.in_(ACTIVE_STATUSES),
            or_(
                IssueRun.id == run.id,
                IssueRun.conversation_id == run.conversation_id if run.conversation_id else False,
            ),
        )
        .limit(1)
    )
    if active:
        raise Conflict("请先结束或取消本任务中的活动运行，再确认正文版本")
    attempt = session.get(StepAttempt, data.attempt_id)
    if (
        not attempt
        or attempt.step_id != step.id
        or attempt.status not in ("tool_calls", "succeeded")
        or not attempt.response
        or PUBLISH.fullmatch(attempt.response)
    ):
        raise Conflict("截断、失败或其他步骤的文本不能作为正式成果")
    previous = current_artifact(session, step.id)
    if (previous.id if previous else None) != data.expected_artifact_id:
        raise Conflict("正式成果版本已变化，请重新查看")
    artifact = publish_delivery(
        session,
        store,
        run,
        step,
        attempt.response,
        provider="owner_reviewed_restore",
        input_ids=attempt.request.get("input_ids", []),
        provenance={
            "source_attempt_id": attempt.id,
            "restored": True,
            "requires_downstream_review": True,
        },
        previous=previous,
    )
    step.status = "succeeded"
    session.add(
        DeliveryCommand(
            step_id=step.id, request_key=key, request_hash=digest, artifact_id=artifact.id
        )
    )
    write_audit(
        session,
        "delivery.restore",
        "从公开正文草稿恢复新成果版本",
        {
            "step_id": step.id,
            "artifact_id": artifact.id,
            "previous": previous.id if previous else None,
        },
    )
    return artifact


def annotations(session, artifact_id):
    if not session.get(Artifact, artifact_id):
        raise NotFound("成果版本")
    return [
        {
            "id": a.id,
            "kind": a.kind,
            "text": a.text,
            "basis": a.basis,
            "calculation": a.calculation,
            "created_at": a.created_at,
            "verification": "arithmetic_only" if a.calculation else "user_label_not_verified",
        }
        for a in session.scalars(
            select(EvidenceAnnotation)
            .where(EvidenceAnnotation.artifact_id == artifact_id)
            .order_by(EvidenceAnnotation.created_at)
        )
    ]


def annotate(session, artifact_id, data):
    lock_graph(session)
    artifact = session.get(Artifact, artifact_id)
    if not artifact:
        raise NotFound("成果版本")
    run = session.get(IssueRun, artifact.issue_run_id)
    if run.conversation_id:
        assert_available(session, session.get(Conversation, run.conversation_id))
    from workbench.runtime.calculation import calculate

    calculation = (
        calculate(data.expression) if data.kind == "calculation" and data.expression else {}
    )
    existing = session.scalar(
        select(EvidenceAnnotation).where(
            EvidenceAnnotation.artifact_id == artifact.id,
            EvidenceAnnotation.kind == data.kind,
            EvidenceAnnotation.text == data.text,
            EvidenceAnnotation.basis == data.basis,
        )
    )
    if existing and existing.calculation == calculation:
        return existing
    if len(annotations(session, artifact.id)) >= 100:
        raise Conflict("此版本的依据标记已达100条")
    row = EvidenceAnnotation(
        artifact_id=artifact.id,
        kind=data.kind,
        text=data.text,
        basis=data.basis,
        calculation=calculation,
    )
    session.add(row)
    session.flush()
    return row
