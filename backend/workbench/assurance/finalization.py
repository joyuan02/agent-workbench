"""Bring a revision back to its parent as a new, read-only synthesis execution."""

from copy import deepcopy
from typing import Annotated

from fastapi import Header, Request
from sqlalchemy import select

from workbench.assurance.models import NotebookRevision
from workbench.assurance.routes import SessionDep, router
from workbench.assurance.schemas import FinalizeRevision, Notebook
from workbench.assurance.service import latest_notebook, review_outputs, with_review_questions
from workbench.common import fingerprint
from workbench.conversations.models import ConversationExecution
from workbench.conversations.registry import get_conversation
from workbench.conversations.schemas import StageUpdate
from workbench.conversations.stages import change_stage
from workbench.conversations.views import describe_execution
from workbench.errors import Conflict
from workbench.issues.service import lock_graph


@router.post("/conversations/{conversation_id}/finalize-revision", status_code=202)
def finalize_revision(
    conversation_id: str,
    data: FinalizeRevision,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    from workbench.assurance.followups import inherit_original_sources, review_request
    from workbench.conversations.service import submit_message
    from workbench.conversations.task_plan import current_plan

    lock_graph(db)
    task = get_conversation(db, conversation_id)
    key = "finalize:" + fingerprint(idempotency_key)
    existing = db.scalar(
        select(ConversationExecution).where(
            ConversationExecution.conversation_id == task.id,
            ConversationExecution.request_key == key,
        )
    )
    if existing:
        if existing.inputs.get("finalization", {}).get("revision_artifact_id") != data.artifact_id:
            raise Conflict("同一整理请求不能替换成果")
        return describe_execution(db, existing)
    latest = latest_notebook(db, task.id)
    if latest["revision"] != data.expected_revision:
        raise Conflict("工作台账已有更新，请刷新后再整理")
    source_execution = current_plan(db, task)
    choices = [
        (c, a)
        for c, a in review_outputs(db, task)
        if a
        and a.id == data.artifact_id
        and (latest_notebook(db, c.id)["data"].get("review_chain") or {}).get("phase") == "revise"
    ]
    if not choices or not source_execution:
        raise Conflict("请选择当前复核链中的修订成果")
    pending = db.scalar(
        select(ConversationExecution.id)
        .where(
            ConversationExecution.conversation_id == task.id,
            ConversationExecution.status.in_(
                [
                    "draft",
                    "queued",
                    "running",
                    "paused",
                    "waiting_dependencies",
                    "pause_requested",
                    "cancel_requested",
                ]
            ),
        )
        .limit(1)
    )
    if pending:
        raise Conflict("本任务还有未处理的执行，请先结束或取消后再整理修订稿")
    if (
        source_execution.plan["participants"][0].get("runtime_driver", {}).get("kind")
        == "agent_executor"
    ):
        raise Conflict("整理定稿请使用模型运行时；完整编码执行器需要单独的工程任务")
    book = with_review_questions(db, task, Notebook.model_validate(latest["data"]))
    artifact = choices[0][1]
    book.claims = Notebook.model_validate(
        {"claims": artifact.validation.get("work_assurance", {}).get("claims", [])}
    ).claims
    book.adopted_artifact_id = None
    db.add(
        NotebookRevision(
            conversation_id=task.id, revision=latest["revision"] + 1, data=book.model_dump()
        )
    )
    db.flush()
    instruction = "根据指定修订成果与逐项复核，整理本任务的新成果。核对原任务要求与原始资料，沿用C/Q编号，保留全部未决事项与条件。仅整理文档，不重复外部操作；产物仍待用户验收。"
    data_request = review_request(db, source_execution, [artifact.id], instruction)
    from workbench.catalog.models import AgentVersion
    from workbench.conversations.registry import get_members

    owner_member = next(
        (
            m
            for m in get_members(db, task.id)
            if db.get(AgentVersion, m.agent_version_id).agent_id == task.owner_agent_id
        ),
        None,
    )
    if not owner_member:
        raise Conflict("请先为父任务指定负责人")
    # Prepare the new execution, then use the normal stage transition for cycle and controls.
    data_request = data_request.model_copy(
        update={"execute": False, "recipient_ids": [owner_member.id]}
    )
    execution = submit_message(
        db, task, data_request, key, request.app.state.settings, request.app.state.artifacts
    )
    execution.status = "draft"
    execution.plan = {**execution.plan, "request": {**execution.plan["request"], "execute": True}}
    change_stage(
        db,
        task,
        StageUpdate(stage="running", expected_revision=task.revision),
        "finalize-start:" + fingerprint(key),
        request.app.state.settings,
        request.app.state.artifacts,
    )
    # A running parent does not change stages; activate its explicit draft through the same API.
    if not execution.plan.get("steps"):
        from workbench.conversations.schemas import TaskRequest
        from workbench.conversations.service import activate_execution

        activate_execution(
            db,
            task,
            execution,
            TaskRequest.model_validate(execution.plan["request"]),
            request.app.state.settings,
            request.app.state.artifacts,
        )
    actor = execution.plan["participants"][0]
    if (
        actor.get("runtime_driver", {}).get("kind") == "agent_executor"
        or actor["agent_config"]["model"]["provider"] == "demo"
        or actor["agent_config"].get("work_contract", {}).get("mode", "off") == "off"
    ):
        raise Conflict("整理定稿需为负责人选择真实模型并启用工作检查")
    inherit_original_sources(db, source_execution, task, execution)
    execution.inputs = {
        **deepcopy(execution.inputs),
        "finalization": {
            "revision_artifact_id": artifact.id,
            "from_execution_id": source_execution.id,
            "owner_requested": True,
        },
    }
    return describe_execution(db, execution)
