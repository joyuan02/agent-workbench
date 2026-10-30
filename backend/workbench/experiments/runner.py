import asyncio

from sqlalchemy import or_, select, update

from workbench.common import now
from workbench.db import Database
from workbench.errors import LeaseLost
from workbench.experiments.models import Episode, ExperimentRun
from workbench.experiments.negotiation import run_episode
from workbench.experiments.schemas import PolicySpec, ScenarioSpec
from workbench.runtime.store import Lease


class ExperimentExecutor:
    def __init__(self, database: Database, lease_seconds: int):
        self.database = database
        self.lease_seconds = lease_seconds

    def claim(self, owner: str) -> Lease | None:
        with self.database.transaction() as session:
            run = session.scalar(
                select(ExperimentRun)
                .where(
                    or_(
                        ExperimentRun.status == "queued",
                        (ExperimentRun.status.in_(("running", "cancel_requested")))
                        & (ExperimentRun.lease_expires_at < now()),
                    )
                )
                .order_by(ExperimentRun.created_at)
                .limit(1)
            )
            if run is None:
                return None
            old_token = run.lease_token
            changed = session.execute(
                update(ExperimentRun)
                .where(
                    ExperimentRun.id == run.id,
                    ExperimentRun.lease_token == old_token,
                    or_(ExperimentRun.status == "queued", ExperimentRun.lease_expires_at < now()),
                )
                .values(
                    status="running" if run.status == "queued" else run.status,
                    lease_owner=owner,
                    lease_token=old_token + 1,
                    lease_expires_at=now() + self.lease_seconds,
                )
            )
            return Lease(run.id, owner, old_token + 1) if changed.rowcount == 1 else None

    def guard(self, session, lease: Lease) -> ExperimentRun:
        changed = session.execute(
            update(ExperimentRun)
            .where(
                ExperimentRun.id == lease.run_id,
                ExperimentRun.lease_owner == lease.owner,
                ExperimentRun.lease_token == lease.token,
                ExperimentRun.status.in_(("running", "cancel_requested")),
            )
            .values(lease_expires_at=now() + self.lease_seconds)
        )
        if changed.rowcount != 1:
            raise LeaseLost()
        return session.get(ExperimentRun, lease.run_id, populate_existing=True)

    async def execute(self, lease: Lease) -> None:
        try:
            with self.database.transaction() as session:
                config = self.guard(session, lease).config
            scenario = ScenarioSpec.model_validate(config["scenario"])
            for index in range(config["cases"]):
                for value in config["policies"]:
                    await asyncio.sleep(0)
                    with self.database.transaction() as session:
                        run = self.guard(session, lease)
                        if run.status == "cancel_requested":
                            run.status = "cancelled"
                            run.finished_at = now()
                            return
                        exists = session.scalar(
                            select(Episode.id).where(
                                Episode.experiment_run_id == run.id,
                                Episode.case_index == index,
                                Episode.policy_key == value["key"],
                            )
                        )
                    if exists:
                        continue
                    result, trajectory = run_episode(
                        scenario, PolicySpec.model_validate(value), index
                    )
                    with self.database.transaction() as session:
                        self.guard(session, lease)
                        session.add(
                            Episode(
                                experiment_run_id=lease.run_id,
                                case_index=index,
                                policy_key=value["key"],
                                business_outcome=result["business_outcome"],
                                result=result,
                                trajectory=trajectory,
                            )
                        )
            with self.database.transaction() as session:
                run = self.guard(session, lease)
                run.status = "cancelled" if run.status == "cancel_requested" else "succeeded"
                run.finished_at = now()
        except LeaseLost:
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            with self.database.transaction() as session:
                run = self.guard(session, lease)
                run.status = "failed"
                run.error = "实验执行异常；请查看服务日志"
                run.finished_at = now()
            raise
