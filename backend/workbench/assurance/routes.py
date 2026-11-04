from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.assurance.models import WorkRecord
from workbench.assurance.schemas import NotebookUpdate, ProfileUpdate
from workbench.assurance.service import (
    frozen_notebook,
    input_coverage,
    save_notebook,
    save_profile,
    skill_profile,
)
from workbench.catalog.models import SkillVersion
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.conversations.registry import get_conversation
from workbench.errors import NotFound
from workbench.runtime.models import Artifact, IssueRun, RunStep

router = APIRouter(prefix="/assurance", tags=["work assurance"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.get("/agents/{agent_id}/versions")
def role_versions(agent_id: str, db: SessionDep):
    from workbench.catalog.models import Agent, AgentVersion

    role = db.get(Agent, agent_id)
    if not role or role.deleted_at:
        raise NotFound("智能体")
    return [
        {
            "id": v.id,
            "version": v.version,
            "mode": v.config.get("work_contract", {}).get("mode", "off"),
            "skill_count": len(v.config.get("skill_version_ids", [])),
        }
        for v in db.scalars(
            select(AgentVersion)
            .where(AgentVersion.agent_id == role.id)
            .order_by(AgentVersion.version.desc())
        )
    ]


@router.get("/skills/{skill_id}")
def get_profile(skill_id: str, db: SessionDep):
    skill = db.get(SkillVersion, skill_id)
    if not skill or skill.deleted_at:
        raise NotFound("Skill")
    return skill_profile(db, skill)


@router.put("/skills/{skill_id}")
def put_profile(skill_id: str, data: ProfileUpdate, db: SessionDep):
    return save_profile(db, skill_id, data)


@router.get("/conversations/{conversation_id}")
def task_work(conversation_id: str, db: SessionDep):
    from workbench.assurance.schemas import Notebook
    from workbench.assurance.service import latest_notebook, review_outputs, with_review_questions

    task = get_conversation(db, conversation_id)
    notebook = frozen_notebook(db, task)
    executions = list(
        db.scalars(
            select(ConversationExecution)
            .where(ConversationExecution.conversation_id == task.id)
            .order_by(ConversationExecution.created_at.desc())
            .limit(15)
        )
    )
    records = []
    for execution in executions:
        runs = (
            list(
                db.scalars(
                    select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id)
                )
            )
            if execution.workflow_id
            else []
        )
        steps = []
        for run in runs:
            for step in db.scalars(
                select(RunStep).where(RunStep.issue_run_id == run.id).order_by(RunStep.ordinal)
            ):
                record = db.get(WorkRecord, step.id)
                data = record.data if record else {}
                artifact = db.scalar(
                    select(Artifact).where(
                        Artifact.producer_step_id == step.id, Artifact.is_current.is_(True)
                    )
                )
                steps.append(
                    {
                        "key": step.key,
                        "step_id": step.id,
                        "status": step.status,
                        "work_state": data.get("state", "legacy"),
                        "draft_available": bool(data.get("last_draft")),
                        "last_feedback": data.get("last_feedback"),
                        "followup": data.get("followup"),
                        "plan": data.get("plan"),
                        "loaded_skill_ids": data.get("loaded_skill_ids", []),
                        "report": {k: v for k, v in data.get("report", {}).items() if k != "body"},
                        "validation": data.get("validation"),
                        "artifact_id": artifact.id if artifact else None,
                    }
                )
        from workbench.assurance.service import parameter_hash

        records.append(
            {
                "id": execution.id,
                "parameter_stale": parameter_hash(
                    execution.inputs.get("work_notebook", {}).get("data", {})
                )
                != parameter_hash(notebook["data"]),
                "status": execution.status,
                "created_at": execution.created_at,
                "coverage": input_coverage(db, notebook, execution.inputs.get("references", [])),
                "reference_count": len(execution.inputs.get("references", [])),
                "steps": steps,
            }
        )
    choices = []
    if task.project_id:
        from workbench.conversations.views import describe_conversation
        from workbench.issues.models import Issue

        choices = [
            describe_conversation(db, c)
            for c in db.scalars(
                select(Conversation)
                .join(Issue, Issue.id == Conversation.issue_id)
                .where(
                    Conversation.project_id == task.project_id,
                    Conversation.id != task.id,
                    Conversation.kind == "workspace",
                    Issue.deleted_at.is_(None),
                )
            )
        ]
    adopted_children = [
        {"id": a.id, "label": c.title, "conversation_id": c.id}
        for c, a in review_outputs(db, task)
        if a and latest_notebook(db, c.id)["data"].get("review_chain", {}).get("phase") == "revise"
    ]
    return {
        "kind": task.kind,
        "notebook": notebook,
        "executions": records,
        "source_choices": choices,
        "revision_choices": adopted_children,
        "review_questions": [
            q.model_dump()
            for q in with_review_questions(
                db, task, Notebook.model_validate(notebook["data"])
            ).questions
        ],
    }


@router.get("/conversations/{conversation_id}/notebook")
def read_notebook(conversation_id: str, db: SessionDep):
    return frozen_notebook(db, get_conversation(db, conversation_id))


@router.get("/steps/{step_id}/draft")
def work_draft(step_id: str, db: SessionDep):
    record = db.get(WorkRecord, step_id)
    if not record:
        raise NotFound("工作草稿")
    return {
        "body": record.data.get("last_draft", ""),
        "status": "draft",
        "meaning": "未通过工作检查，不是正式成果",
    }


@router.put("/conversations/{conversation_id}/notebook")
def update_notebook(conversation_id: str, data: NotebookUpdate, db: SessionDep):
    return save_notebook(db, get_conversation(db, conversation_id), data)
