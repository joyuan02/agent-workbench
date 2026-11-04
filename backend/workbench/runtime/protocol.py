"""Prevent a mixed API/Worker upgrade from dispatching incompatible authority rules."""

from sqlalchemy import func, select

from workbench.common import now
from workbench.errors import Conflict
from workbench.runtime.models import WorkerHeartbeat

EXECUTION_PROTOCOL = 10
WORKER_PREFIX = f"worker-v{EXECUTION_PROTOCOL}-"


def incompatible_worker_count(session):
    return session.scalar(
        select(func.count())
        .select_from(WorkerHeartbeat)
        .where(
            WorkerHeartbeat.last_seen > now() - 10,
            ~WorkerHeartbeat.owner.startswith(WORKER_PREFIX),
        )
    )


def require_compatible_workers(session):
    if incompatible_worker_count(session):
        raise Conflict("仍有旧版执行进程在线，请停止并重新启动 API 和 Worker 后再运行任务")
