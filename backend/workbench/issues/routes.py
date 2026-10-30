from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.common import StrictModel
from workbench.errors import NotFound
from workbench.issues import service
from workbench.issues.models import Issue
from workbench.issues.schemas import IssueCreate, IssueUpdate
from workbench.issues.templates import create_debate

router = APIRouter(tags=["issues"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


class DebateCreate(StrictModel):
    title: str = Field(min_length=1, max_length=150)
    goal: str = Field(min_length=1, max_length=10000)
    background: str = Field(default="", max_length=30000)
    agent_version_ids: list[str] = Field(min_length=4, max_length=4)


@router.get("/issues")
def list_issues(db: SessionDep):
    return [
        service.describe_issue(db, issue)
        for issue in db.scalars(
            select(Issue).where(Issue.deleted_at.is_(None)).order_by(Issue.created_at.desc())
        )
    ]


@router.get("/issues/{issue_id}")
def get_issue(issue_id: str, db: SessionDep):
    issue = db.get(Issue, issue_id)
    if issue is None:
        raise NotFound("Issue")
    return service.describe_issue(db, issue)


@router.post("/issues", status_code=201)
def create_issue(data: IssueCreate, db: SessionDep):
    return service.create_issue(db, data)


@router.patch("/issues/{issue_id}")
def update_issue(issue_id: str, data: IssueUpdate, db: SessionDep):
    return service.update_issue(db, issue_id, data)


@router.post("/templates/debate", status_code=201)
def debate_template(data: DebateCreate, db: SessionDep):
    return create_debate(db, data.title, data.goal, data.background, data.agent_version_ids)
