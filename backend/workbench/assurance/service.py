from copy import deepcopy

from sqlalchemy import select

from workbench.assurance.calculations import evaluate
from workbench.assurance.models import NotebookRevision, SkillProfileRevision
from workbench.assurance.schemas import Notebook, SkillProfile
from workbench.catalog.models import SkillVersion
from workbench.common import fingerprint
from workbench.conversations.models import Conversation, Message
from workbench.errors import Conflict, NotFound
from workbench.issues.service import lock_graph
from workbench.runtime.models import Artifact, IssueRun


def latest_notebook(session, conversation_id):
    row = session.scalar(
        select(NotebookRevision)
        .where(NotebookRevision.conversation_id == conversation_id)
        .order_by(NotebookRevision.revision.desc())
        .limit(1)
    )
    return {
        "revision": row.revision if row else 0,
        "data": deepcopy(row.data) if row else Notebook().model_dump(),
    }


def execution_goal(session, execution):
    return execution.plan.get("goal") or session.get(Message, execution.source_message_id).content


def save_notebook(session, task, update):
    lock_graph(session)
    current = latest_notebook(session, task.id)
    if current["revision"] != update.expected_revision:
        raise Conflict("工作记录已更新，请刷新后保留最新修改")
    if update.data.review_chain != Notebook.model_validate(current["data"]).review_chain:
        raise Conflict("复核链标识由平台生成，不能修改")
    if update.data.improvements != Notebook.model_validate(current["data"]).improvements:
        raise Conflict("改进草案请通过专门的生成与发布入口管理")
    from workbench.assurance.shared_parameters import prepare, validate_sharing

    validate_sharing(session, task, update.data)
    effective, local, _shared = prepare(session, task, update.data)
    update = update.model_copy(update={"data": effective})
    if update.data.auto_review:
        if task.kind != "workspace":
            raise Conflict("自动复核链请在工作区任务启用；私聊结果可手动安排独立复核")
        from workbench.catalog.models import Agent

        for identity in [
            task.owner_agent_id,
            update.data.review_agent_id,
            update.data.revision_agent_id or task.owner_agent_id,
        ]:
            agent = session.get(Agent, identity) if identity else None
            if not agent or agent.deleted_at:
                raise Conflict("自动复核需要选择有效的复核人和修订人")
            from workbench.catalog.service import describe_agent

            config = describe_agent(session, agent)["config"]
            if config.get("work_contract", {}).get("mode", "off") == "off":
                raise Conflict(f"请先为{agent.name}启用工作检查，再开启自动复核")
            if config.get("model", {}).get("provider") == "demo":
                raise Conflict(f"请为{agent.name}配置真实模型；演示角色不执行自动复核")
    for identity in update.data.required_task_ids:
        source = session.get(Conversation, identity)
        from workbench.issues.models import Issue

        issue = session.get(Issue, source.issue_id) if source and source.issue_id else None
        if (
            not source
            or source.id == task.id
            or source.project_id != task.project_id
            or source.kind != "workspace"
            or not issue
            or issue.deleted_at is not None
        ):
            raise Conflict("上游要求请选择同项目内的其他工作区任务")
    if update.data.adopted_artifact_id:
        require_clearance(with_review_questions(session, task, update.data))
        artifact = session.get(Artifact, update.data.adopted_artifact_id)
        run = session.get(IssueRun, artifact.issue_run_id) if artifact else None
        if not run or run.conversation_id != task.id:
            raise Conflict("只能采纳本任务的正式成果")
        quality = artifact.validation.get("work_assurance", {})
        if (update.data.parameters or update.data.checks) and quality.get(
            "parameter_contract_hash"
        ) != parameter_hash(update.data):
            raise Conflict("参数或核算口径已更新，请沿用原引用重新分析后再采纳")
        decisions = {
            q.key: q
            for q in update.data.questions
            if q.owner_decision
            and q.decision_for_artifact_id == artifact.id
            and q.status in {"closed", "not_applicable", "accepted_risk"}
        }
        conditional = (
            bool(quality.get("blocking_questions"))
            and set(quality["blocking_questions"]) <= set(decisions)
            and not quality.get("pending_checkpoints")
            and quality.get("coverage", {}).get("complete", True)
            and not any(
                c.get("hard") and not c["passed"]
                for c in quality.get("calculation", {}).get("checks", [])
            )
            and not any(
                c.get("hard") and not c["passed"]
                for result in quality.get("calculations", [])
                for c in result.get("result", {}).get("checks", [])
            )
        )
        if quality and quality.get("status") != "checks_passed" and not conditional:
            raise Conflict("该成果仍有缺项或未完成检查，不能作为已采纳定稿")
    evaluate(update.data.parameters, update.data.checks)
    row = NotebookRevision(
        conversation_id=task.id, revision=current["revision"] + 1, data=local.model_dump()
    )
    session.add(row)
    session.flush()
    return {"revision": row.revision, "data": row.data}


def require_clearance(notebook):
    blockers = [
        q.key
        for q in notebook.questions
        if q.blocks_stage == notebook.target_stage
        and q.status not in {"closed", "not_applicable", "accepted_risk"}
    ]
    numeric = evaluate(notebook.parameters, notebook.checks)
    failed = [c["key"] for c in numeric["checks"] if c.get("hard") and not c["passed"]]
    if blockers or failed:
        raise Conflict(
            "仍有未关闭的阶段问题或不符合的必需核算关系",
            details={"blocking_questions": blockers, "failed_checks": failed},
        )


def require_task_acceptance(session, task):
    notebook = Notebook.model_validate(frozen_notebook(session, task)["data"])
    require_clearance(with_review_questions(session, task, notebook))


def review_outputs(session, task):
    from workbench.conversations.task_plan import current_plan
    from workbench.issues.models import Issue

    current = current_plan(session, task)
    if not current or not task.issue_id:
        return []
    result = []
    for child in session.scalars(
        select(Conversation)
        .join(Issue, Issue.id == Conversation.issue_id)
        .where(
            Issue.parent_id == task.issue_id,
            Issue.deleted_at.is_(None),
            Conversation.project_id == task.project_id,
        )
    ):
        book = latest_notebook(session, child.id)["data"]
        chain = book.get("review_chain") or {}
        if (
            chain.get("root_conversation_id") != task.id
            or chain.get("root_execution_id") != current.id
        ):
            continue
        artifact = session.scalar(
            select(Artifact)
            .join(IssueRun, IssueRun.id == Artifact.issue_run_id)
            .where(IssueRun.conversation_id == child.id, Artifact.is_current.is_(True))
            .order_by(Artifact.created_at.desc())
            .limit(1)
        )
        result.append((child, artifact))
    return sorted(result, key=lambda row: row[1].created_at if row[1] else row[0].created_at)


def with_review_questions(session, task, notebook):
    from workbench.assurance.schemas import Question

    result = notebook.model_copy(deep=True)
    inherited = {}
    latest_run = session.scalar(
        select(IssueRun)
        .where(IssueRun.conversation_id == task.id)
        .order_by(IssueRun.created_at.desc())
        .limit(1)
    )
    if latest_run:
        for artifact in session.scalars(
            select(Artifact)
            .where(Artifact.issue_run_id == latest_run.id, Artifact.is_current.is_(True))
            .order_by(Artifact.created_at)
        ):
            for question in artifact.validation.get("work_assurance", {}).get("questions", []):
                inherited[question["key"]] = question
    for _child, artifact in review_outputs(session, task):
        if artifact:
            for question in artifact.validation.get("work_assurance", {}).get("questions", []):
                inherited[question["key"]] = question
    existing = {q.key: q for q in result.questions}
    for key, incoming in inherited.items():
        prior = existing.get(key)
        same_question = prior and all(
            getattr(prior, field) == incoming.get(field, "")
            for field in ("claim", "original", "question", "blocks_stage")
        )
        decision_matches = (
            prior
            and prior.owner_decision
            and prior.decision_for_artifact_id == incoming.get("source_artifact_id")
            and same_question
        )
        if not decision_matches:
            existing[key] = Question.model_validate(incoming)
    result.questions = list(existing.values())
    return result


def skill_profile(session, skill):
    row = session.scalar(
        select(SkillProfileRevision)
        .where(SkillProfileRevision.skill_id == skill.id)
        .order_by(SkillProfileRevision.revision.desc())
        .limit(1)
    )
    return {
        "revision": row.revision if row else 0,
        "origin": "owner" if row else "inferred",
        "package_hash": skill.package_hash,
        "data": deepcopy(row.data) if row else SkillProfile(purpose=skill.description).model_dump(),
    }


def save_profile(session, skill_id, update):
    lock_graph(session)
    skill = session.get(SkillVersion, skill_id)
    if not skill or skill.deleted_at:
        raise NotFound("Skill")
    if skill_profile(session, skill)["revision"] != update.expected_revision:
        raise Conflict("用途卡已更新，请刷新后再编辑")
    row = SkillProfileRevision(
        skill_id=skill_id, revision=update.expected_revision + 1, data=update.data.model_dump()
    )
    session.add(row)
    session.flush()
    return skill_profile(session, skill)


def source_task_ids(session, references):
    result = set()
    for ref in references:
        if ref.get("kind") == "message":
            message = session.get(Message, ref["id"])
            if message:
                result.add(message.conversation_id)
        elif ref.get("kind") == "artifact":
            artifact = session.get(Artifact, ref["id"])
            run = session.get(IssueRun, artifact.issue_run_id) if artifact else None
            if run and run.conversation_id:
                result.add(run.conversation_id)
    return result


def input_coverage(session, notebook, references):
    supplied = source_task_ids(session, references)
    required = notebook["data"].get("required_task_ids", [])
    missing = [identity for identity in required if identity not in supplied]
    return {
        "required": len(required),
        "provided": len(set(required) & supplied),
        "missing_task_ids": missing,
        "complete": not missing,
    }


def lineage_ids(session, run, step, input_ids):
    from workbench.framework.context_policy import effective_policy

    inputs = run.manifest.get("inputs", {})
    definition = next((s for s in run.manifest.get("steps", []) if s["key"] == step.key), {})
    policy = effective_policy(inputs, definition)
    references = inputs.get("references", [])
    if policy.reference_ids is not None:
        references = [r for r in references if r["id"] in policy.reference_ids]
    ids = list(input_ids)
    for ref in references:
        if (
            run.manifest.get("project_workflow_run_id") or inputs.get("independent_review")
        ) and ref.get("kind") == "artifact":
            ids.append(ref["id"])
        if ref.get("kind") == "message" and ref.get("artifact_id"):
            message = session.get(Message, ref["id"])
            if (
                message
                and message.artifact_id == ref["artifact_id"]
                and fingerprint(message.content) == ref.get("content_hash")
            ):
                ids.append(message.artifact_id)
    return list(dict.fromkeys(ids))


def frozen_notebook(session, task, *, include_shared=True):
    notebook = latest_notebook(session, task.id)
    from workbench.assurance.shared_parameters import prepare

    if include_shared:
        effective, _local, shared = prepare(
            session, task, Notebook.model_validate(notebook["data"])
        )
        notebook = {**notebook, "data": effective.model_dump(), **shared}
    return {
        **notebook,
        "content_hash": fingerprint(notebook),
        "calculation": evaluate(
            Notebook.model_validate(notebook["data"]).parameters,
            Notebook.model_validate(notebook["data"]).checks,
        ),
    }


def parameter_hash(book):
    data = book.model_dump() if isinstance(book, Notebook) else book
    parameters = [
        {key: p.get(key, "") for key in ("key", "value", "unit", "expression", "scenario")}
        for p in data.get("parameters", [])
    ]
    checks = [
        {key: c.get(key) for key in ("key", "left", "operator", "right", "unit", "hard")}
        for c in data.get("checks", [])
    ]
    return fingerprint(
        {
            "parameters": sorted(parameters, key=lambda p: p["key"]),
            "checks": sorted(checks, key=lambda c: c["key"]),
            "target_stage": data.get("target_stage", "交付"),
        }
    )
