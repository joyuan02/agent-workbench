from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.conversations.registry import create_conversation
from workbench.conversations.schemas import ConversationCreate
from workbench.errors import Conflict, DomainError
from workbench.issues.service import lock_graph
from workbench.project_workflows import actions, comparison, setup, usage
from workbench.project_workflows.execution import nodes_for
from workbench.project_workflows.models import (
    NodeBinding,
    NodeRun,
    NodeSubmission,
    ProjectWorkflow,
    ProjectWorkflowRun,
    WorkflowEvent,
    WorkflowTemplate,
    WorkflowTemplateVersion,
)
from workbench.project_workflows.schemas import (
    Command,
    Decision,
    Revision,
    RunPreview,
    RunStart,
    Setup,
    Submit,
    TemplateCreate,
    TemplateEdit,
    WorkflowCreate,
    WorkflowEdit,
)
from workbench.projects.service import get_project
from workbench.runtime.artifacts import describe_artifact
from workbench.runtime.models import Artifact

router = APIRouter(tags=["project-workflows"])
Db = Annotated[Session, Depends(session, scope="function")]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=120)]


def version_json(row):
    return {
        "id": row.id,
        "version": row.version,
        "definition": row.definition,
        "definition_hash": row.definition_hash,
        "created_at": row.created_at,
    }


def template_json(db, row):
    versions = db.scalars(
        select(WorkflowTemplateVersion)
        .filter_by(template_id=row.id)
        .order_by(WorkflowTemplateVersion.version.desc())
    )
    return {
        "id": row.id,
        "title": row.title,
        "draft_revision": row.draft_revision,
        "definition": row.draft_definition,
        "builtin": bool(row.builtin_key),
        "versions": [version_json(version) for version in versions],
    }


def workflow_json(row):
    return {
        "id": row.id,
        "project_id": row.project_id,
        "parent_conversation_id": row.parent_conversation_id,
        "template_version_id": row.template_version_id,
        "title": row.title,
        "draft_revision": row.draft_revision,
        "definition": row.definition,
        "mapping": {key: item["conversation_id"] for key, item in row.mapping.items()},
        "role_bindings": row.role_bindings,
    }


def run_json(row):
    return {
        "id": row.id,
        "workflow_id": row.project_workflow_id,
        "status": row.status,
        "revision": row.revision,
        "created_at": row.created_at,
        "finished_at": row.finished_at,
        "predecessor_run_id": row.predecessor_run_id,
        "change_baseline_run_id": (row.snapshot.get("change_review") or {}).get("baseline_run_id"),
        "change_plan": row.snapshot.get("change_plan"),
        "template_version_id": row.snapshot.get("template_version_id"),
        "snapshot_hash": row.snapshot_hash,
    }


@router.get("/workflow-templates")
def templates(db: Db):
    return [
        template_json(db, row)
        for row in db.scalars(select(WorkflowTemplate).order_by(WorkflowTemplate.title))
    ]


@router.post("/workflow-templates", status_code=201)
def new_template(data: TemplateCreate, db: Db, key: Key):
    lock_graph(db)

    def write():
        row = WorkflowTemplate(
            title=data.title, draft_definition=data.definition.model_dump(mode="json")
        )
        db.add(row)
        db.flush()
        return template_json(db, row)

    return setup.command(db, "templates", key, data.model_dump(mode="json"), write)


@router.put("/workflow-templates/{identity}/draft")
def edit_template(identity: str, data: TemplateEdit, db: Db):
    lock_graph(db)
    row = setup.get(db, WorkflowTemplate, identity)
    if row.builtin_key:
        raise Conflict("请复制内置模板后编辑")
    setup.revision(row, data.expected_revision, "draft_revision")
    row.draft_definition = data.definition.model_dump(mode="json")
    row.draft_revision += 1
    return template_json(db, row)


@router.post("/workflow-templates/{identity}/versions", status_code=201)
def publish_template(identity: str, data: Revision, db: Db, key: Key):
    lock_graph(db)
    row = setup.get(db, WorkflowTemplate, identity)

    def write():
        setup.revision(row, data.expected_revision, "draft_revision")
        return version_json(setup.publish(db, row))

    return setup.command(db, f"template:{identity}", key, data.model_dump(), write)


@router.get("/projects/{identity}/workflows")
def workflows(identity: str, db: Db):
    get_project(db, identity)
    return [
        workflow_json(row)
        for row in db.scalars(
            select(ProjectWorkflow)
            .filter_by(project_id=identity)
            .order_by(ProjectWorkflow.created_at.desc())
        )
    ]


@router.post("/projects/{identity}/workflow-setup-preview")
def setup_preview(identity: str, data: Setup, db: Db):
    return setup.setup_preview(db, identity, data)


@router.post("/projects/{identity}/workflows", status_code=201)
def create_workflow(identity: str, data: WorkflowCreate, db: Db, key: Key):
    lock_graph(db)
    return setup.command(
        db,
        f"project:{identity}",
        key,
        data.model_dump(mode="json"),
        lambda: workflow_json(setup.create(db, identity, data)),
    )


@router.get("/project-workflows/{identity}")
def detail(identity: str, db: Db):
    return workflow_json(setup.get(db, ProjectWorkflow, identity))


@router.put("/project-workflows/{identity}")
def edit(identity: str, data: WorkflowEdit, db: Db):
    lock_graph(db)
    row = setup.get(db, ProjectWorkflow, identity)
    setup.revision(row, data.expected_revision, "draft_revision")
    get_project(db, row.project_id, writable=True)
    parent = (
        setup.task(db, row.project_id, row.parent_conversation_id)
        if row.parent_conversation_id
        else None
    )
    if not parent and data.definition.nodes:
        parent = create_conversation(
            db, ConversationCreate(project_id=row.project_id, title=data.title)
        )
        row.parent_conversation_id = parent.id
    if parent and parent.id in data.mapping.values():
        raise Conflict("流程的父任务不能同时是节点")
    row.mapping = setup.materialize(
        db, row.project_id, parent, data.definition, data.mapping, data.role_bindings
    )
    row.title, row.definition, row.role_bindings = (
        data.title,
        data.definition.model_dump(mode="json"),
        data.role_bindings,
    )
    row.draft_revision += 1
    return workflow_json(row)


@router.post("/project-workflows/{identity}/run-preview")
def preview(identity: str, data: RunPreview, request: Request, db: Db):
    flow = setup.get(db, ProjectWorkflow, identity)
    return actions.preview(db, flow, data, request.app.state.settings, request.app.state.artifacts)


@router.post("/project-workflows/{identity}/runs", status_code=202)
def start(identity: str, data: RunStart, request: Request, db: Db, key: Key):
    lock_graph(db)
    flow = setup.get(db, ProjectWorkflow, identity)

    def write():
        if flow.draft_revision != data.expected_revision:
            raise DomainError("preview_stale", "工作流草稿已变化，请重新预检", 409)
        return actions.start(
            db, flow, data, request.app.state.settings, request.app.state.artifacts
        )

    payload = data.model_dump(
        mode="json", exclude={"change_review"} if data.change_review is None else None
    )
    return setup.command(db, f"start:{identity}", key, payload, write)


@router.get("/project-workflows/{identity}/runs")
def history(identity: str, db: Db):
    setup.get(db, ProjectWorkflow, identity)
    return [
        run_json(run)
        for run in db.scalars(
            select(ProjectWorkflowRun)
            .filter_by(project_workflow_id=identity)
            .order_by(ProjectWorkflowRun.created_at.desc())
            .limit(100)
        )
    ]


@router.get("/project-workflow-runs/{identity}")
def run_detail(identity: str, db: Db):
    run = setup.get(db, ProjectWorkflowRun, identity)
    nodes = nodes_for(db, run)
    origin_ids = {
        node.reused_from_node_run_id for node in nodes.values() if node.reused_from_node_run_id
    }
    origins = (
        {node.id: node for node in db.scalars(select(NodeRun).where(NodeRun.id.in_(origin_ids)))}
        if origin_ids
        else {}
    )
    rows = []
    for spec in run.snapshot["definition"]["nodes"]:
        node = nodes[spec["key"]]
        snapshot = run.snapshot["nodes"][node.node_key]
        actor = snapshot["actor"]
        inputs = [
            {
                **binding.source,
                "input_key": binding.input_key,
                "artifact_id": binding.artifact_id,
                "content_hash": binding.content_hash,
            }
            for binding in db.scalars(
                select(NodeBinding).filter_by(node_run_id=node.id).order_by(NodeBinding.input_key)
            )
        ]
        submission = db.scalar(select(NodeSubmission).filter_by(node_run_id=node.id))
        allowed = {
            "paused": "continue_node",
            "failed": "retry_failed_node",
            "awaiting_input": "submit",
            "awaiting_review": "decision",
        }.get(node.status)
        if node.status == "blocked" and not node.execution_id:
            allowed = "recheck_blocked_node"
        artifact = db.get(Artifact, node.output_artifact_id) if node.output_artifact_id else None
        origin = origins.get(node.reused_from_node_run_id)
        rows.append(
            {
                "key": node.node_key,
                "title": spec["title"],
                "kind": spec["kind"],
                "status": node.status,
                "reason": node.reason,
                "revision": node.revision,
                "conversation_id": node.conversation_id,
                "execution_id": node.execution_id,
                "reused_from": {
                    "run_id": origin.run_id,
                    "node_key": origin.node_key,
                    "node_run_id": origin.id,
                    "artifact_id": node.output_artifact_id,
                }
                if origin
                else None,
                "actor": actor["name"] if actor else None,
                "agent_version_id": actor["agent_version_id"] if actor else None,
                "fields": spec["fields"],
                "depends_on": spec["depends_on"],
                "inputs": inputs,
                "review_input_key": spec["review_input_key"],
                "final": spec["final"],
                "output": describe_artifact(artifact) if artifact else None,
                "submission": submission.data if submission else None,
                "available_actions": [allowed]
                if allowed and not run.finished_at and not run.stop_intent
                else [],
            }
        )
    return {**run_json(run), "nodes": rows}


@router.get("/project-workflow-runs/{identity}/usage")
def run_usage(identity: str, db: Db):
    return usage.summarize(db, setup.get(db, ProjectWorkflowRun, identity))


@router.get("/project-workflow-runs/{identity}/comparison")
def run_comparison(
    identity: str, against: Annotated[str, Query(min_length=1, max_length=36)], db: Db
):
    return comparison.compare(db, identity, against)


@router.get("/project-workflow-runs/{identity}/events")
def events(identity: str, db: Db, after: int = 0):
    setup.get(db, ProjectWorkflowRun, identity)
    rows = list(
        db.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.run_id == identity, WorkflowEvent.id > after)
            .order_by(WorkflowEvent.id)
            .limit(200)
        )
    )
    return {
        "events": [
            {
                "id": row.id,
                "kind": row.kind,
                "node_key": row.node_key,
                "data": row.data,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "next_cursor": rows[-1].id if rows else after,
    }


@router.post("/project-workflow-runs/{identity}/nodes/{node_key}/submit")
def submit(identity: str, node_key: str, data: Submit, db: Db, key: Key):
    lock_graph(db)
    run = setup.get(db, ProjectWorkflowRun, identity)
    return setup.command(
        db,
        f"run:{identity}",
        key,
        {"submit": node_key, **data.model_dump()},
        lambda: actions.submit(db, run, node_key, data),
    )


@router.post("/project-workflow-runs/{identity}/nodes/{node_key}/decision")
def decide(identity: str, node_key: str, data: Decision, request: Request, db: Db, key: Key):
    lock_graph(db)
    run = setup.get(db, ProjectWorkflowRun, identity)
    return setup.command(
        db,
        f"run:{identity}",
        key,
        {"decide": node_key, **data.model_dump()},
        lambda: actions.decide(db, run, node_key, data, request.app.state.artifacts),
    )


@router.post("/project-workflow-runs/{identity}/commands")
def command(identity: str, data: Command, request: Request, db: Db, key: Key):
    lock_graph(db)
    run = setup.get(db, ProjectWorkflowRun, identity)

    def write():
        if data.action == "cancel":
            setup.revision(run, data.expected_revision)
        return actions.run_command(
            db, run, data, request.app.state.settings, request.app.state.artifacts
        )

    return setup.command(db, f"run:{identity}", key, data.model_dump(), write)
