"""Owner-requested input replay and new review/revision nodes; original deliveries stay immutable."""

from typing import Annotated

from fastapi import Header, Request
from sqlalchemy import select

from workbench.assurance.routes import SessionDep, router
from workbench.assurance.schemas import Reanalysis, ReviewRequest
from workbench.assurance.service import frozen_notebook, input_coverage
from workbench.catalog.models import Agent, AgentVersion
from workbench.common import fingerprint, new_id
from workbench.conversations.models import ConversationExecution, Message
from workbench.conversations.registry import create_conversation, get_conversation
from workbench.conversations.schemas import ConversationCreate, MemberCreate, TaskRequest
from workbench.errors import Conflict, NotFound
from workbench.runtime.models import Artifact, IssueRun


def refresh_sources(db, task, inputs):
    from workbench.conversations.inputs import message_snapshot
    from workbench.projects.service import background_snapshot
    from workbench.resources.scopes import require_message

    references = []
    for ref in inputs.get("references", []):
        if ref["kind"] == "message" and not ref.get("artifact_id"):
            references.append(ref)
            continue
        message = db.get(Message, ref["id"]) if ref["kind"] == "message" else None
        artifact = db.get(Artifact, ref["id"]) if ref["kind"] == "artifact" else None
        run = db.get(IssueRun, artifact.issue_run_id) if artifact else None
        cid = message.conversation_id if message else run.conversation_id if run else None
        latest = (
            db.scalar(
                select(Message)
                .where(
                    Message.conversation_id == cid,
                    Message.role == "assistant",
                    Message.artifact_id.is_not(None),
                )
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if cid
            else None
        )
        if latest:
            require_message(db, latest, task.id, set(inputs.get("cases", [])))
            references.append({"kind": "message", **message_snapshot(latest)})
        else:
            references.append(ref)
    inputs["references"] = references
    inputs["project_background"] = background_snapshot(db, task)
    inputs["work_notebook"] = frozen_notebook(db, task)


@router.post("/conversations/{conversation_id}/reanalyze", status_code=202)
def reanalyze(
    conversation_id: str,
    data: Reanalysis,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    from workbench.conversations.recovery import rerun_from
    from workbench.conversations.views import describe_execution
    from workbench.issues.service import lock_graph

    lock_graph(db)
    task = get_conversation(db, conversation_id)
    key = "work:" + fingerprint(idempotency_key)
    existing = db.scalar(
        select(ConversationExecution).where(
            ConversationExecution.conversation_id == task.id,
            ConversationExecution.request_key == key,
        )
    )
    if existing:
        if existing.request_hash != fingerprint(data.model_dump()):
            raise Conflict("相同请求标识不能用于不同的重新分析")
        return describe_execution(db, existing)
    original = db.get(ConversationExecution, data.execution_id)
    if not original or original.conversation_id != task.id:
        raise NotFound("本任务执行")
    if not original.plan.get("steps"):
        raise Conflict("原执行尚未形成步骤")

    def transform(inputs, plan):
        if data.mode == "new":
            inputs["references"], inputs["attachment_refs"] = [], []
        elif data.mode == "latest":
            refresh_sources(db, task, inputs)
        if data.use_current_notebook or not inputs.get("work_notebook", {}).get("revision"):
            inputs["work_notebook"] = frozen_notebook(db, task)
        coverage = input_coverage(db, inputs["work_notebook"], inputs.get("references", []))
        if not coverage["complete"] and not data.allow_partial:
            raise Conflict("上游资料未齐；请补齐或明确选择仅评议现有资料", details=coverage)
        inputs.update(
            history=[]
            if data.mode == "new"
            else [m for m in inputs.get("history", []) if m.get("role") == "user"],
            history_sources=[],
            mode="independent",
            history_truncated=False,
        )
        inputs["reanalysis"] = {
            "mode": data.mode,
            "from_execution_id": original.id,
            "exclude_previous_answer": True,
            "coverage": coverage,
        }
        plan["goal"] = (
            data.content if data.mode == "new" else plan["goal"] + "\n本轮补充要求：" + data.content
        )
        return inputs, plan

    result = rerun_from(
        db,
        task,
        original,
        original.plan["steps"][0]["key"],
        request.app.state.settings,
        request.app.state.artifacts,
        transform=transform,
        rerun_all=True,
    )
    result.request_key, result.request_hash = key, fingerprint(data.model_dump())
    db.get(Message, result.source_message_id).references = result.inputs.get("references", [])
    return describe_execution(db, result)


@router.post("/conversations/{conversation_id}/review", status_code=201)
def arrange_review(conversation_id: str, data: ReviewRequest, request: Request, db: SessionDep):
    from workbench.conversations.service import submit_message
    from workbench.conversations.views import describe_conversation
    from workbench.issues.service import lock_graph

    lock_graph(db)
    task = get_conversation(db, conversation_id)
    artifact = db.get(Artifact, data.artifact_id)
    run = db.get(IssueRun, artifact.issue_run_id) if artifact else None
    if not run or run.conversation_id != task.id:
        raise Conflict("请选择本任务的正式成果")
    agent = db.get(Agent, data.agent_id)
    if not agent or agent.deleted_at:
        raise NotFound("智能体")
    version = db.scalar(
        select(AgentVersion)
        .where(AgentVersion.agent_id == agent.id)
        .order_by(AgentVersion.version.desc())
        .limit(1)
    )
    label = "独立复核" if data.action == "review" else "修订"
    message = db.scalar(select(Message).where(Message.artifact_id == artifact.id))
    description = f"{label}指定成果版本。沿用原C/Q编号，检查原文、答辩与解决标准，允许质询不成立。只处理本轮有依据的变更；现实证据不足转为待验证，不重复历史已生效的操作。"
    child = create_conversation(
        db,
        ConversationCreate(
            kind="workspace",
            project_id=task.project_id,
            use_project_background=task.use_project_background,
            title=(label + " · " + task.title)[:200],
            owner_agent_id=agent.id,
            parent_issue_id=task.issue_id if task.kind == "workspace" else None,
            members=[MemberCreate(agent_version_id=version.id, alias=agent.name)],
            description=description,
        ),
    )
    from workbench.assurance.models import NotebookRevision
    from workbench.assurance.schemas import Notebook

    source_execution = (
        db.get(ConversationExecution, run.manifest.get("execution_id"))
        if run.manifest.get("execution_id")
        else None
    )
    book = Notebook.model_validate(
        run.manifest.get("inputs", {}).get("work_notebook", {}).get("data", {})
    )
    book.auto_review, book.review_chain, book.adopted_artifact_id = False, None, None
    book.share_project_parameters = False
    inherited = run.manifest.get("inputs", {}).get("work_notebook", {})
    inherited_keys = set(inherited.get("inherited_parameter_keys", []))
    inherited_checks = set(inherited.get("inherited_check_keys", []))
    if (
        run.manifest.get("inputs", {})
        .get("work_notebook", {})
        .get("data", {})
        .get("share_project_parameters")
    ):
        inherited_keys = {p.key for p in book.parameters}
        inherited_checks = {c.key for c in book.checks}
    book.parameters = [p for p in book.parameters if p.key not in inherited_keys]
    book.checks = [
        c.model_copy(update={"hard": False}) for c in book.checks if c.key not in inherited_checks
    ]
    book.target_stage = "复核交付" if data.action == "review" else "修订交付"
    quality = artifact.validation.get("work_assurance", {})
    book = Notebook.model_validate(
        {
            **book.model_dump(),
            "claims": quality.get("claims", book.model_dump()["claims"]),
            "questions": quality.get("questions", book.model_dump()["questions"]),
        }
    )
    db.add(NotebookRevision(conversation_id=child.id, revision=1, data=book.model_dump()))
    db.flush()
    from workbench.assurance.followups import review_request

    execution = submit_message(
        db,
        child,
        review_request(db, source_execution, [artifact.id], description + "\n" + data.instruction)
        if source_execution
        else TaskRequest(
            content=description + "\n" + data.instruction,
            context_mode="independent",
            message_ids=[message.id] if message else [],
            artifact_ids=[] if message else [artifact.id],
            case_ids=run.manifest.get("inputs", {}).get("cases", []),
        ),
        "work-review:" + new_id(),
        request.app.state.settings,
        request.app.state.artifacts,
    )
    from workbench.conversations.schemas import StageUpdate
    from workbench.conversations.stages import change_stage

    change_stage(
        db,
        child,
        StageUpdate(stage="running", expected_revision=child.revision),
        "work-review-start:" + new_id(),
        request.app.state.settings,
        request.app.state.artifacts,
    )
    if source_execution:
        from workbench.assurance.followups import inherit_original_sources

        inherit_original_sources(db, source_execution, child, execution)
    return describe_conversation(db, child)
