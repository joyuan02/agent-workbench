from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.common import now
from workbench.errors import Conflict, NotFound
from workbench.experiments import service
from workbench.experiments.models import Episode, ExperimentRun
from workbench.experiments.schemas import ExperimentCreate

router = APIRouter(tags=["experiments"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.post("/experiments", status_code=202)
def create_experiment(data: ExperimentCreate, db: SessionDep):
    return service.create_experiment(db, data)


@router.get("/experiments")
def list_experiments(db: SessionDep):
    return [
        service.describe_experiment(db, run)
        for run in db.scalars(
            select(ExperimentRun).order_by(ExperimentRun.created_at.desc()).limit(100)
        )
    ]


@router.get("/experiments/{experiment_id}")
def get_experiment(experiment_id: str, db: SessionDep):
    run = db.get(ExperimentRun, experiment_id)
    if run is None:
        raise NotFound("实验")
    return service.describe_experiment(db, run, detail=True)


@router.post("/experiments/{experiment_id}/cancel")
def cancel_experiment(experiment_id: str, db: SessionDep):
    run = db.get(ExperimentRun, experiment_id)
    if run is None:
        raise NotFound("实验")
    if run.status not in ("queued", "running"):
        raise Conflict("当前实验不能取消")
    run.status = "cancelled" if run.status == "queued" else "cancel_requested"
    if run.status == "cancelled":
        run.finished_at = now()
    return service.describe_experiment(db, run)


@router.get("/episodes/{episode_id}")
def get_episode(episode_id: str, db: SessionDep):
    episode = db.get(Episode, episode_id)
    if episode is None:
        raise NotFound("实验轨迹")
    return service.describe_episode(episode, include_trajectory=True)
