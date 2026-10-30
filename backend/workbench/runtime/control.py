"""One lifecycle boundary for model calls and capability calls.

Observation never renews a lease. Publishing still uses RuntimeStore.guard in a
write transaction; a successful local await is not permission to publish.
"""

import asyncio
from dataclasses import dataclass

from workbench.common import now
from workbench.conversations.runtime_gate import execution_allowed
from workbench.errors import DomainError


@dataclass(frozen=True)
class ControlState:
    status: str
    elapsed_seconds: float
    remaining_seconds: float
    allowed: bool


def observe(store, lease, session):
    run = store.observe(session, lease)
    from workbench.resources.scopes import check_cases, check_sources

    check_cases(session, run)
    check_sources(session, run)
    elapsed = run.active_elapsed_seconds + max(0, now() - (run.last_active_at or now()))
    limit = run.manifest.get("execution_limits", {}).get("total_timeout_seconds", 3600)
    return ControlState(
        run.status,
        elapsed,
        max(0, limit - elapsed),
        run.status == "running" and execution_allowed(session, run),
    )


def require_running(state):
    if not state.allowed:
        raise DomainError(
            "execution_interrupted",
            "执行已暂停或取消；远端停止状态需以实际回执为准",
            details={
                "phase": "execution",
                "remote_stop_confirmed": False,
                "execution_status": state.status,
            },
        )
    if state.remaining_seconds <= 0:
        raise DomainError("task_time_budget", "任务累计运行时间已达上限，已有结果保留")


async def controlled_await(awaitable, store, lease, *, timeout=None):
    """Bound the entire call, including non-streaming tools, and always reap it."""
    task = asyncio.ensure_future(awaitable)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout if timeout is not None else None
    try:
        while True:
            with store.database.transaction() as session:
                state = observe(store, lease, session)
            require_running(state)
            remaining = state.remaining_seconds
            if deadline is not None:
                remaining = min(remaining, deadline - loop.time())
            if remaining <= 0:
                raise DomainError("operation_timeout", "功能调用超时，远端结果需核对")
            if task.done():
                return task.result()
            await asyncio.wait({task}, timeout=min(0.5, remaining))
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
