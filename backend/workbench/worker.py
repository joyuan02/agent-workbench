import asyncio
import logging
from uuid import uuid4

from workbench.common import now
from workbench.config import Settings, get_settings
from workbench.conversations.dispatch import dispatch_pending
from workbench.conversations.stages import reconcile_task_stages
from workbench.db import Database
from workbench.experiments.runner import ExperimentExecutor
from workbench.permissions.operations import reconcile_approvals
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.executor import IssueExecutor
from workbench.runtime.models import WorkerHeartbeat
from workbench.runtime.protocol import WORKER_PREFIX
from workbench.runtime.service import reconcile_workflows, resolve_dependencies
from workbench.runtime.store import RuntimeStore

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, database: Database, settings: Settings):
        from workbench.framework.extensions import install_extensions

        install_extensions(settings)
        self.database = database
        self.settings = settings
        self.owner = f"{WORKER_PREFIX}{uuid4()}"
        from workbench.runtime.http_clients import HttpClients

        self.clients = HttpClients()
        self.runtime = RuntimeStore(database, settings.lease_seconds)
        self.issues = IssueExecutor(
            self.runtime, ArtifactStore(settings.resolved_artifact_dir()), settings
        )
        self.experiments = ExperimentExecutor(database, settings.lease_seconds)
        self.tasks: set[asyncio.Task] = set()
        from workbench.attachments.jobs import AttachmentJobRunner

        self.attachments = AttachmentJobRunner(database, settings)
        self._prefer_experiment = False

    async def tick(self) -> None:
        await self.attachments.tick()
        finished = {task for task in self.tasks if task.done()}
        for task in finished:
            try:
                task.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Worker task failed")
        self.tasks -= finished
        with self.database.transaction() as session:
            heartbeat = session.get(WorkerHeartbeat, self.owner)
            if heartbeat is None:
                session.add(
                    WorkerHeartbeat(
                        owner=self.owner,
                        last_seen=now(),
                        concurrency=self.settings.worker_concurrency,
                    )
                )
            else:
                heartbeat.last_seen = now()
            reconcile_approvals(session)
            resolve_dependencies(session)
            reconcile_workflows(session)
            from workbench.project_workflows.execution import (
                reconcile as reconcile_project_workflows,
            )

            reconcile_project_workflows(session, self.issues.artifacts)
            dispatch_pending(session)
            reconcile_task_stages(session)
            from workbench.assurance.followups import reconcile as reconcile_work_checks

            reconcile_work_checks(session, self.settings)
            from workbench.memory.service import cleanup

            cleanup(session)
        while len(self.tasks) < self.settings.worker_concurrency:
            executors = (
                [self.experiments, self.issues]
                if self._prefer_experiment
                else [self.issues, self.experiments]
            )
            found = False
            for executor in executors:
                lease = (
                    self.runtime.claim(self.owner)
                    if executor is self.issues
                    else self.experiments.claim(self.owner)
                )
                if lease:
                    self.tasks.add(asyncio.create_task(self._execute(executor, lease)))
                    self._prefer_experiment = not self._prefer_experiment
                    found = True
                    break
            if not found:
                break

    async def _execute(self, executor, lease):
        from workbench.runtime.http_clients import pool_scope

        with pool_scope(self.clients):
            await executor.execute(lease)

    async def run_forever(self, *, ready: asyncio.Event | None = None) -> None:
        logger.info("Worker started: %s", self.owner)
        try:
            while True:
                await self.tick()
                if ready is not None:
                    ready.set()
                    ready = None
                await asyncio.sleep(0.2)
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.clients.close()
            await self.attachments.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    database = Database(settings.resolved_database_url())
    database.migrate()
    try:
        asyncio.run(Worker(database, settings).run_forever())
    except KeyboardInterrupt:
        pass
    finally:
        database.close()


if __name__ == "__main__":
    main()
