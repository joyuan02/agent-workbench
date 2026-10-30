from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.errors import NotFound
from workbench.evaluation.models import EvaluationRun
from workbench.evaluation.schemas import EvaluationCreate
from workbench.evaluation.service import create_comparison, describe

router = APIRouter(tags=["evaluation"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.post("/evaluations", status_code=201)
def create(data: EvaluationCreate, db: SessionDep):
    return create_comparison(db, data)


@router.get("/evaluations")
def list_runs(db: SessionDep):
    return [
        describe(row, detail=False)
        for row in db.scalars(
            select(EvaluationRun).order_by(EvaluationRun.created_at.desc()).limit(50)
        )
    ]


@router.get("/evaluations/{identity}")
def detail(identity: str, db: SessionDep):
    row = db.get(EvaluationRun, identity)
    if row is None:
        raise NotFound("评估记录")
    return describe(row)
