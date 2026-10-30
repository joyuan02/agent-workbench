"""Database-backed account admission, shared across workers and channel aliases."""

import asyncio
from contextlib import asynccontextmanager

from sqlalchemy import String, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import fingerprint, new_id, now
from workbench.db import Base
from workbench.errors import DomainError


class CallPermit(Base):
    __tablename__ = "model_call_permits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account: Mapped[str] = mapped_column(String(64), index=True)
    started_at: Mapped[float] = mapped_column(default=now)
    expires_at: Mapped[float] = mapped_column()
    finished: Mapped[bool] = mapped_column(default=False)
    capacity: Mapped[int] = mapped_column(default=2)


class AccountCooldown(Base):
    __tablename__ = "model_account_cooldowns"
    account: Mapped[str] = mapped_column(String(64), primary_key=True)
    until: Mapped[float] = mapped_column(default=0)


class ResourceWaiter(Base):
    __tablename__ = "resource_waiters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[float] = mapped_column(default=now)
    expires_at: Mapped[float]


@asynccontextmanager
async def admit(database, config, key, observer=None):
    from urllib.parse import urlsplit

    account = fingerprint(
        {
            "host": urlsplit(config.base_url).hostname,
            "account": config.account_group or fingerprint(key),
        }
    )
    identity = new_id()
    started = now()
    admitted = False
    waiting = False
    retries = 0
    try:
        while not admitted:
            with database.transaction() as session:
                from workbench.issues.service import lock_graph

                lock_graph(session)
                clock = now()
                session.execute(delete(ResourceWaiter).where(ResourceWaiter.expires_at <= clock))
                if not waiting:
                    session.add(
                        ResourceWaiter(
                            id=identity,
                            account=account,
                            created_at=started,
                            expires_at=started + config.total_timeout_seconds + 30,
                        )
                    )
                    session.flush()
                    waiting = True
                head = session.scalar(
                    select(ResourceWaiter.id)
                    .where(ResourceWaiter.account == account, ResourceWaiter.expires_at > clock)
                    .order_by(ResourceWaiter.created_at, ResourceWaiter.id)
                    .limit(1)
                )
                session.execute(delete(CallPermit).where(CallPermit.expires_at < clock - 86400))
                live = list(
                    session.scalars(
                        select(CallPermit).where(
                            CallPermit.account == account,
                            CallPermit.finished.is_(False),
                            CallPermit.expires_at > clock,
                        )
                    )
                )
                capacity = min([config.max_concurrent_calls, *[p.capacity for p in live]])
                count = session.scalar(
                    select(func.count())
                    .select_from(CallPermit)
                    .where(CallPermit.account == account, CallPermit.started_at > clock - 60)
                )
                cooldown = session.get(AccountCooldown, account)
                admitted = (
                    head == identity
                    and len(live) < capacity
                    and (not config.requests_per_minute or count < config.requests_per_minute)
                    and (not cooldown or cooldown.until <= clock)
                )
                if admitted:
                    session.execute(delete(ResourceWaiter).where(ResourceWaiter.id == identity))
                    session.add(
                        CallPermit(
                            id=identity,
                            account=account,
                            started_at=clock,
                            expires_at=clock + config.total_timeout_seconds + 30,
                            capacity=config.max_concurrent_calls,
                        )
                    )
            if not admitted:
                if now() - started > config.total_timeout_seconds:
                    raise DomainError(
                        "channel_queue_timeout",
                        "等待运行时请求名额超时；尚未发送模型请求",
                        details={"request_sent": False},
                    )
                if observer:
                    await observer(
                        {"kind": "queued", "elapsed": now() - started, "request_sent": False}
                    )
                retries += 1
                await asyncio.sleep(min(1.0, 0.1 * 1.5 ** min(retries, 6)))
        yield
    except DomainError as exc:
        delay = exc.details.get("diagnostics", {}).get("retry_after_seconds", 0)
        if delay and admitted:
            with database.transaction() as session:
                from workbench.issues.service import lock_graph

                lock_graph(session)
                row = session.get(AccountCooldown, account)
                if row:
                    row.until = max(row.until, now() + delay)
                else:
                    session.add(AccountCooldown(account=account, until=now() + delay))
        raise
    finally:
        if waiting:
            with database.transaction() as session:
                session.execute(delete(ResourceWaiter).where(ResourceWaiter.id == identity))
        if admitted:
            with database.transaction() as session:
                permit = session.get(CallPermit, identity)
                if permit:
                    permit.finished = True
