from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.errors import NotFound
from workbench.simulation.sessions import (
    ComparisonCreate,
    ScenarioComparison,
    ScenarioDefinition,
    ScenarioSession,
    compare,
    create_scenario,
    describe,
)

router = APIRouter(tags=["scenario-sessions"])
Db = Annotated[Session, Depends(session)]


@router.get("/scenarios")
def list_scenarios(db: Db):
    return [
        describe(row, False)
        for row in db.scalars(select(ScenarioSession).order_by(ScenarioSession.created_at.desc()))
    ]


@router.post("/scenarios", status_code=201)
def create(data: ScenarioDefinition, db: Db):
    return create_scenario(db, data)


@router.get("/scenarios/{identity}")
def detail(identity: str, db: Db):
    row = db.get(ScenarioSession, identity)
    if not row:
        raise NotFound("规则场景")
    return describe(row)


@router.post("/scenario-comparisons", status_code=201)
async def create_comparison(data: ComparisonCreate, db: Db):
    return await compare(db, data)


@router.get("/scenario-comparisons")
def list_comparisons(db: Db):
    return [
        {
            "id": r.id,
            "title": r.title,
            "config_hash": r.config_hash,
            "results": r.results,
            "created_at": r.created_at,
        }
        for r in db.scalars(
            select(ScenarioComparison).order_by(ScenarioComparison.created_at.desc()).limit(30)
        )
    ]
