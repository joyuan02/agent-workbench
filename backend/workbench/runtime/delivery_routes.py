from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.conversations.registry import get_conversation
from workbench.conversations.review_notes import cancel_note, create_note, describe_note
from workbench.runtime.delivery_models import ReviewNote
from workbench.runtime.delivery_publication import describe_delivery
from workbench.runtime.delivery_review import annotate, annotations, restore_draft, step_history
from workbench.runtime.delivery_schemas import (
    AnnotationCreate,
    ArtifactReview,
    PublishDraft,
    ReviewNoteCreate,
)

router = APIRouter(tags=["deliveries"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.get("/steps/{step_id}/deliveries")
def deliveries(step_id: str, request: Request, db: SessionDep):
    return step_history(db, step_id, request.app.state.artifacts)


@router.post("/steps/{step_id}/deliveries/restore")
def restore(
    step_id: str,
    data: PublishDraft,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    return describe_delivery(
        db,
        restore_draft(db, step_id, data, idempotency_key, request.app.state.artifacts),
        request.app.state.artifacts,
        content=True,
    )


@router.get("/artifacts/{artifact_id}/annotations")
def evidence(artifact_id: str, db: SessionDep):
    return annotations(db, artifact_id)


@router.post("/artifacts/{artifact_id}/annotations", status_code=201)
def mark(artifact_id: str, data: AnnotationCreate, db: SessionDep):
    row = annotate(db, artifact_id, data)
    return next(a for a in annotations(db, artifact_id) if a["id"] == row.id)


@router.get("/conversations/{conversation_id}/notes")
def notes(conversation_id: str, db: SessionDep):
    get_conversation(db, conversation_id)
    return [
        describe_note(db, n)
        for n in db.scalars(
            select(ReviewNote)
            .where(ReviewNote.conversation_id == conversation_id)
            .order_by(ReviewNote.created_at)
        )
    ]


@router.post("/conversations/{conversation_id}/notes", status_code=201)
def forward(
    conversation_id: str,
    data: ReviewNoteCreate,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    return describe_note(
        db, create_note(db, get_conversation(db, conversation_id), data, idempotency_key)
    )


@router.post("/conversations/{conversation_id}/notes/{note_id}/cancel")
def cancel_forward(conversation_id: str, note_id: str, db: SessionDep):
    return describe_note(db, cancel_note(db, get_conversation(db, conversation_id), note_id))


@router.post("/artifacts/{artifact_id}/review")
def review_artifact(artifact_id: str, data: ArtifactReview, db: SessionDep):
    return apply_artifact_review(db, artifact_id, data)


def apply_artifact_review(db, artifact_id, data):
    from workbench.common import now
    from workbench.errors import Conflict, NotFound
    from workbench.issues.identity import assert_available
    from workbench.issues.service import lock_graph
    from workbench.permissions.policy import write_audit
    from workbench.runtime.models import Artifact, IssueRun
    from workbench.runtime.service import emit

    lock_graph(db)
    artifact = db.get(Artifact, artifact_id)
    if not artifact:
        raise NotFound("成果")
    run = db.get(IssueRun, artifact.issue_run_id)
    if run.conversation_id:
        assert_available(db, get_conversation(db, run.conversation_id))
    if artifact.content_hash != data.expected_hash:
        raise Conflict("成果版本已变化，请刷新审查")
    review = {
        "accepted": data.accepted,
        "note": data.note,
        "created_at": now(),
        "content_hash": artifact.content_hash,
        "reviewer": "user",
    }
    validation = dict(artifact.validation)
    validation["human_review"] = "accepted" if data.accepted else "changes_requested"
    validation["reviews"] = [*validation.get("reviews", []), review]
    artifact.validation = validation
    write_audit(db, "artifacts.review", "用户审查成果", {"artifact_id": artifact.id, **review})
    emit(
        db,
        run.workflow_run_id,
        run.id,
        "artifact_reviewed",
        artifact_id=artifact.id,
        accepted=data.accepted,
    )
    return {"artifact_id": artifact.id, "validation": validation}
