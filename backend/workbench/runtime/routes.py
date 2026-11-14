import asyncio
import json
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.errors import NotFound
from workbench.runtime import service
from workbench.runtime.artifacts import describe_artifact
from workbench.runtime.models import Artifact, IssueRun, RunEvent, RunStep, StepAttempt, WorkflowRun
from workbench.runtime.schemas import RunAction, WorkflowStart

router = APIRouter(tags=["runtime"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.post("/run-previews")
def preview(data: WorkflowStart, request: Request, db: SessionDep):
    return service.snapshot_plan(db, data, request.app.state.settings)


@router.post("/workflow-runs", status_code=202)
def start(
    data: WorkflowStart,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    workflow = service.start_workflow(db, data, idempotency_key, request.app.state.settings)
    return service.describe_workflow(db, workflow, detail=True)


@router.get("/workflow-runs")
def list_runs(db: SessionDep, issue_id: str | None = None):
    query = select(WorkflowRun)
    if issue_id is not None:
        query = query.join(IssueRun).where(IssueRun.issue_id == issue_id)
    return [
        service.describe_workflow(db, item)
        for item in db.scalars(query.order_by(WorkflowRun.created_at.desc()).limit(100))
    ]


@router.get("/workflow-runs/{workflow_id}")
def get_run(workflow_id: str, db: SessionDep):
    workflow = db.get(WorkflowRun, workflow_id)
    if workflow is None:
        raise NotFound("流程运行")
    result = service.describe_workflow(db, workflow, detail=True)
    run_ids = [run["id"] for run in result["runs"]]
    result["artifacts"] = [
        describe_artifact(artifact)
        for artifact in db.scalars(
            select(Artifact).where(Artifact.issue_run_id.in_(run_ids)).order_by(Artifact.created_at)
        )
    ]
    result["events"] = [
        {
            "id": event.id,
            "issue_run_id": event.issue_run_id,
            "kind": event.kind,
            "payload": event.payload,
            "created_at": event.created_at,
        }
        for event in db.scalars(
            select(RunEvent)
            .where(RunEvent.workflow_run_id == workflow_id)
            .order_by(RunEvent.id)
            .limit(1000)
        )
    ]
    return result


@router.post("/issue-runs/{run_id}/actions")
def action(run_id: str, data: RunAction, request: Request, db: SessionDep):
    from workbench.issues.service import lock_graph
    from workbench.project_workflows.reservations import assert_free

    lock_graph(db)
    current = db.get(IssueRun, run_id)
    if current and current.conversation_id:
        assert_free(db, current.conversation_id)
    if data.action == "retry":
        from workbench.common import new_id
        from workbench.conversations.models import Conversation, ConversationExecution
        from workbench.conversations.recovery import execute_action
        from workbench.conversations.schemas import ExecutionAction

        run = db.get(IssueRun, run_id)
        if run and run.conversation_id:
            execution = db.scalar(
                select(ConversationExecution).where(
                    ConversationExecution.workflow_id == run.workflow_run_id
                )
            )
            execute_action(
                db,
                db.get(Conversation, run.conversation_id),
                execution,
                ExecutionAction(action="retry"),
                new_id(),
                request.app.state.settings,
                request.app.state.artifacts,
            )
            return service.describe_run(run)
    return service.apply_action(db, run_id, data.action)


@router.get("/issue-runs/{run_id}/context")
def context(run_id: str, db: SessionDep):
    from workbench.runtime.public_evidence import public_request

    run = db.get(IssueRun, run_id)
    if run is None:
        raise NotFound("运行")
    attempts = list(
        db.scalars(
            select(StepAttempt)
            .join(RunStep, StepAttempt.step_id == RunStep.id)
            .where(RunStep.issue_run_id == run.id)
            .order_by(StepAttempt.started_at)
        )
    )
    return {
        "manifest": run.manifest,
        "bound_input_ids": run.bound_input_ids,
        "attempts": [
            {
                "id": attempt.id,
                "step_id": attempt.step_id,
                "number": attempt.number,
                "status": attempt.status,
                "request": public_request(attempt.request),
                "usage": attempt.usage,
                "error": attempt.error,
                "diagnostics": attempt.tool_response.get("diagnostics", {}),
                "partial_response": (attempt.response or "") if attempt.status == "failed" else "",
            }
            for attempt in attempts
        ],
    }


@router.get("/issue-runs/{run_id}/diagnosis")
def diagnosis(run_id: str, db: SessionDep):
    from workbench.runtime.diagnosis import diagnose

    run = db.get(IssueRun, run_id)
    if run is None:
        raise NotFound("运行")
    return diagnose(db, run)


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str, request: Request, db: SessionDep):
    artifact = db.get(Artifact, artifact_id)
    if artifact is None:
        raise NotFound("成果")
    from workbench.runtime.delivery_publication import describe_delivery

    return describe_delivery(db, artifact, request.app.state.artifacts, content=True)


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, request: Request, db: SessionDep):
    artifact = db.get(Artifact, artifact_id)
    if artifact is None:
        raise NotFound("成果")
    name = quote(artifact.title + ".md", safe="")
    return Response(
        content=request.app.state.artifacts.read(artifact),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=artifact.md; filename*=UTF-8''{name}"
        },
    )


@router.get("/artifacts/{artifact_id}/files/{index}")
def download_file(artifact_id: str, index: int, request: Request, db: SessionDep):
    from workbench.resources.files import read_file

    artifact = db.get(Artifact, artifact_id)
    files = artifact.validation.get("files", []) if artifact else []
    if not 0 <= index < len(files):
        raise NotFound("导出文件")
    ref = files[index]
    return Response(
        read_file(request.app.state.artifacts, ref),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename=export; filename*=UTF-8''"
            + quote(ref["path"].split("/")[-1], safe="")
        },
    )


@router.get("/runs/{workflow_id}/events")
async def events(
    workflow_id: str,
    request: Request,
    after: int = 0,
    last_event_id: Annotated[str | None, Header()] = None,
):
    database = request.app.state.database
    with database.transaction() as db:
        if db.get(WorkflowRun, workflow_id) is None:
            raise NotFound("流程运行")
    try:
        cursor = max(after, int(last_event_id or 0))
    except ValueError:
        cursor = after

    async def generate():
        nonlocal cursor
        while not await request.is_disconnected():
            with database.transaction() as db:
                rows = list(
                    db.scalars(
                        select(RunEvent)
                        .where(RunEvent.workflow_run_id == workflow_id, RunEvent.id > cursor)
                        .order_by(RunEvent.id)
                        .limit(200)
                    )
                )
                data = [
                    (
                        row.id,
                        {
                            "kind": row.kind,
                            "payload": row.payload,
                            "issue_run_id": row.issue_run_id,
                        },
                    )
                    for row in rows
                ]
            for event_id, value in data:
                cursor = event_id
                yield f"id: {event_id}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"
            if not data:
                yield ": heartbeat\n\n"
            await asyncio.sleep(0.75)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
