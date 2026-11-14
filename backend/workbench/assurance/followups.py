"""Bounded, owner-configured review/revise DAG nodes. No model can enable this loop."""

import logging
from copy import deepcopy

from sqlalchemy import select

from workbench.assurance.models import NotebookRevision, WorkRecord
from workbench.assurance.schemas import Notebook, ReviewChain
from workbench.assurance.service import execution_goal, latest_notebook
from workbench.catalog.models import Agent, AgentVersion
from workbench.conversations.models import Conversation, ConversationExecution, Message
from workbench.conversations.registry import create_conversation
from workbench.conversations.schemas import ConversationCreate, TaskRequest
from workbench.conversations.service import submit_message
from workbench.errors import Conflict, DomainError
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.models import Artifact, IssueRun, RunStep

logger = logging.getLogger(__name__)


def reconcile(session, settings):
    rows = session.execute(
        select(WorkRecord, RunStep, IssueRun)
        .join(RunStep, RunStep.id == WorkRecord.step_id)
        .join(IssueRun, IssueRun.id == RunStep.issue_run_id)
        .where(
            RunStep.status == "succeeded",
            IssueRun.conversation_id.is_not(None),
            WorkRecord.data["followup"].as_string().is_(None),
        )
        .order_by(WorkRecord.created_at)
        .limit(150)
    ).all()
    for record, step, run in rows:
        if record.data.get("followup"):
            continue
        if run.manifest.get("project_workflow_run_id"):
            record.data = {**record.data, "followup": {"status": "project_workflow"}}
            continue
        if run.manifest.get("inputs", {}).get("finalization"):
            record.data = {
                **record.data,
                "followup": {
                    "status": "finalized",
                    "message": "已整理为父任务新成果，等待用户验收",
                },
            }
            continue
        config = Notebook.model_validate(
            run.manifest.get("inputs", {}).get("work_notebook", {}).get("data", {})
        )
        if not config.auto_review:
            record.data = {**record.data, "followup": {"status": "not_enabled"}}
            continue
        try:
            with session.begin_nested():
                outcome = schedule(session, settings, record, step, run, config)
        except DomainError as exc:
            outcome = {"status": "needs_owner", "message": exc.message}
        except Exception:
            logger.exception("Work follow-up stopped for step %s", step.id)
            outcome = {
                "status": "needs_owner",
                "message": "自动复核内部处理失败，已停止，请查看运行日志",
            }
        record.data = {**record.data, "followup": outcome}


def schedule(session, settings, record, step, run, config):
    artifact = session.scalar(
        select(Artifact).where(Artifact.producer_step_id == step.id, Artifact.is_current.is_(True))
    )
    if not artifact:
        return {"status": "needs_owner", "message": "尚无可复核的正式成果"}
    chain = config.review_chain
    root_id = chain.root_conversation_id if chain else run.conversation_id
    root = session.get(Conversation, root_id)
    current = session.get(Conversation, run.conversation_id)
    from workbench.issues.identity import assert_available

    assert_available(session, current)
    assert_available(session, root)
    if root.archived or current.archived or root.stage == "completed":
        return {"status": "stopped", "message": "任务已归档或验收，自动复核停止"}
    latest = latest_notebook(session, root.id)
    if not latest["data"].get("auto_review"):
        return {"status": "stopped", "message": "用户已关闭自动复核"}
    if root.project_id != current.project_id:
        raise Conflict("复核链必须位于同一项目")
    root_execution = (
        session.get(ConversationExecution, chain.root_execution_id)
        if chain
        else session.get(ConversationExecution, run.manifest["execution_id"])
    )
    if not root_execution or root_execution.conversation_id != root.id:
        raise Conflict("复核链的原执行不匹配")
    if latest["revision"] != root_execution.inputs.get("work_notebook", {}).get("revision"):
        return {"status": "needs_owner", "message": "工作记录已有新版本，请用当前工作记录重新分析"}
    from workbench.assurance.service import frozen_notebook, parameter_hash

    if parameter_hash(
        root_execution.inputs.get("work_notebook", {}).get("data", {})
    ) != parameter_hash(frozen_notebook(session, root)["data"]):
        return {"status": "needs_owner", "message": "共享参数已有变化，请按新基准重新分析"}
    phase, cycle = "review", 1
    candidate = artifact.id
    questions = artifact.validation.get("work_assurance", {}).get("questions", [])
    unresolved = [
        q for q in questions if q["status"] not in {"closed", "not_applicable", "accepted_risk"}
    ]
    if chain and chain.phase == "review":
        if not unresolved:
            return {"status": "reviewed", "message": "本轮未留下待处置问题；仍需用户验收"}
        if all(
            q.get("requires_external") or q["status"] == "pending_verification" for q in unresolved
        ):
            return {"status": "needs_evidence", "message": "剩余问题需要现实证据；自动修订停止"}
        phase, cycle, candidate = "revise", chain.cycle, chain.candidate_artifact_id
    elif chain and chain.phase == "revise":
        previous = session.get(Artifact, chain.candidate_artifact_id)
        if previous and previous.content_hash == artifact.content_hash:
            return {"status": "needs_owner", "message": "修订没有产生新内容，自动循环停止"}
        phase, cycle = "review", chain.cycle + 1
        if cycle > config.max_review_cycles:
            return {"status": "needs_owner", "message": "达到用户设定的复核轮次，保留问题等待处理"}
    if chain and chain.phase == "review" and chain.cycle >= config.max_review_cycles:
        # The final correction is kept, but no new review/revision loop is created afterward.
        cycle = chain.cycle
    agent_id = (
        config.review_agent_id
        if phase == "review"
        else (config.revision_agent_id or root.owner_agent_id)
    )
    role = session.get(Agent, agent_id) if agent_id else None
    if not role or role.deleted_at:
        raise Conflict("自动复核所选智能体已不可用")
    version = session.scalar(
        select(AgentVersion)
        .where(AgentVersion.agent_id == role.id)
        .order_by(AgentVersion.version.desc())
        .limit(1)
    )
    if version.config.get("work_contract", {}).get("mode", "off") == "off":
        raise Conflict("自动复核只支持可提供工作回执的模型运行时")
    label = "独立复核" if phase == "review" else "问题修订"
    child = create_conversation(
        session,
        ConversationCreate(
            kind="workspace",
            project_id=root.project_id,
            parent_issue_id=root.issue_id if root.kind == "workspace" else None,
            use_project_background=root.use_project_background,
            owner_agent_id=role.id,
            title=f"{label} {cycle} · {root.title}"[:200],
            description=f"{label}指定成果。逐条处理原C/Q编号与原文，允许质询不成立；区分已答辩、程序核算、现实验证和用户风险接受。保留未解问题，不以措辞变化冒充改善。本轮只读取资料并生成成果，不执行外部写操作。",
        ),
    )
    book = deepcopy(config)
    book.share_project_parameters = False
    inherited = run.manifest.get("inputs", {}).get("work_notebook", {})
    inherited_keys = set(inherited.get("inherited_parameter_keys", []))
    inherited_checks = set(inherited.get("inherited_check_keys", []))
    if config.share_project_parameters:
        inherited_keys = {p.key for p in book.parameters}
        inherited_checks = {c.key for c in book.checks}
    book.parameters = [p for p in book.parameters if p.key not in inherited_keys]
    book.checks = [
        c.model_copy(update={"hard": False}) for c in book.checks if c.key not in inherited_checks
    ]
    book.target_stage = "复核交付" if phase == "review" else "修订交付"
    book.adopted_artifact_id = None
    book.claims = Notebook.model_validate(
        {"claims": artifact.validation.get("work_assurance", {}).get("claims", [])}
    ).claims
    book.questions = Notebook.model_validate(
        {**book.model_dump(), "questions": questions}
    ).questions
    book.review_chain = ReviewChain(
        root_conversation_id=root.id,
        root_execution_id=root_execution.id,
        candidate_artifact_id=candidate,
        phase=phase,
        cycle=cycle,
    )
    session.add(NotebookRevision(conversation_id=child.id, revision=1, data=book.model_dump()))
    session.flush()
    refs = list(dict.fromkeys([artifact.id, candidate]))
    execution = submit_message(
        session,
        child,
        review_request(session, root_execution, refs, child.description),
        "work-auto:" + artifact.id,
        settings,
        ArtifactStore(settings.artifact_dir),
    )
    from workbench.conversations.schemas import StageUpdate
    from workbench.conversations.stages import change_stage

    change_stage(
        session,
        child,
        StageUpdate(stage="running", expected_revision=child.revision),
        "work-auto-start:" + artifact.id,
        settings,
        ArtifactStore(settings.artifact_dir),
    )
    inherit_original_sources(session, root_execution, child, execution)
    return {
        "status": "scheduled",
        "conversation_id": child.id,
        "phase": phase,
        "cycle": cycle,
        "message": label + "已创建，保留原始资料快照",
    }


def inherit_original_sources(session, source_execution, child, execution):
    """Copy only originally selected facts, recheck case visibility, preserve attachment versions."""
    from workbench.assurance.service import frozen_notebook

    inputs = deepcopy(source_execution.inputs)
    inputs["original_goal"] = execution_goal(session, source_execution)
    original_refs = inputs.get("references", [])
    from workbench.resources.scopes import require_message

    cases = set(inputs.get("cases", []))
    for ref in original_refs:
        if ref["kind"] == "message":
            require_message(session, session.get(Message, ref["id"]), child.id, cases)
        elif ref["kind"] == "artifact":
            source = session.scalar(select(Message).where(Message.artifact_id == ref["id"]))
            if source:
                require_message(session, source, child.id, cases)
    unique = {}
    for ref in [*original_refs, *execution.inputs["references"]]:
        unique.setdefault((ref["kind"], ref["id"]), ref)
    inputs["references"] = list(unique.values())
    inputs.update(
        history=[m for m in inputs.get("history", []) if m.get("role") == "user"],
        history_sources=[],
        mode="independent",
        history_truncated=False,
        research_recheck_only=False,
        read_only_work=True,
        work_notebook=frozen_notebook(session, child),
    )
    inputs.pop("research", None)
    execution.inputs = inputs
    session.get(Message, execution.source_message_id).references = inputs["references"]


def review_request(session, source_execution, artifacts, instruction):
    refs = source_execution.inputs.get("references", [])
    messages = list(dict.fromkeys(r["id"] for r in refs if r["kind"] == "message"))
    committed = list(dict.fromkeys(r["id"] for r in refs if r["kind"] == "artifact"))
    materials = list(dict.fromkeys(r["id"] for r in refs if r["kind"] == "material"))
    for identity in dict.fromkeys(artifacts):
        if identity in committed:
            continue
        message = session.scalar(select(Message).where(Message.artifact_id == identity))
        if message and (message.id in messages or len(messages) < 20):
            if message.id not in messages:
                messages.append(message.id)
        elif len(committed) < 20:
            committed.append(identity)
        else:
            raise Conflict("原始来源与新成果超过本轮引用数量，请先整理来源后再复核")
    return TaskRequest(
        content=instruction,
        context_mode="independent",
        message_ids=messages,
        artifact_ids=committed,
        material_ids=materials,
        case_ids=source_execution.inputs.get("cases", []),
    )
