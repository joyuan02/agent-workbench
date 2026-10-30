import asyncio
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import event, func, select

from tests.conftest import create_single
from workbench.channels.gate import CallPermit, ResourceWaiter, admit
from workbench.errors import DomainError
from workbench.runtime.control import controlled_await, observe
from workbench.runtime.http_clients import HttpClients
from workbench.runtime.models import IssueRun
from workbench.runtime.store import RuntimeStore


@pytest.mark.asyncio
async def test_control_observation_does_not_write_and_pause_reaps_callback(client, database):
    item = create_single(client)
    response = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [item["id"]]},
        headers={"Idempotency-Key": "control"},
    )
    assert response.status_code == 202
    store = RuntimeStore(database, 10)
    lease = store.claim("test-worker")
    statements = []

    def capture(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(database.engine, "before_cursor_execute", capture)
    try:
        with database.transaction() as db:
            assert observe(store, lease, db).allowed
    finally:
        event.remove(database.engine, "before_cursor_execute", capture)
    assert not any(
        s.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE")) for s in statements
    )
    stopped = asyncio.Event()

    async def callback():
        try:
            with database.transaction() as db:
                db.get(IssueRun, lease.run_id).status = "pause_requested"
            await asyncio.sleep(30)
        finally:
            stopped.set()

    with pytest.raises(DomainError) as error:
        await controlled_await(callback(), store, lease)
    assert error.value.code == "execution_interrupted" and stopped.is_set()


@pytest.mark.asyncio
async def test_resource_fifo_and_cancelled_waiter_cleanup(client, database):
    config = SimpleNamespace(
        base_url="https://example.com",
        account_group="test-account",
        max_concurrent_calls=1,
        requests_per_minute=None,
        total_timeout_seconds=10,
    )
    entered, release = asyncio.Event(), asyncio.Event()
    order = []

    async def first():
        async with admit(database, config, "k"):
            entered.set()
            await release.wait()

    async def next_call(number):
        async with admit(database, config, "k"):
            order.append(number)

    async def waiting(count):
        async with asyncio.timeout(3):
            while True:
                with database.transaction() as db:
                    actual = db.scalar(select(func.count()).select_from(ResourceWaiter))
                if actual == count:
                    return
                await asyncio.sleep(0.01)

    first_task = asyncio.create_task(first())
    await entered.wait()
    cancelled = asyncio.create_task(next_call(0))
    await waiting(1)
    cancelled.cancel()
    await asyncio.gather(cancelled, return_exceptions=True)
    await waiting(0)
    second = asyncio.create_task(next_call(1))
    await waiting(1)
    third = asyncio.create_task(next_call(2))
    await waiting(2)
    release.set()
    await asyncio.gather(first_task, second, third)
    assert order == [1, 2]
    with database.transaction() as db:
        assert db.scalar(select(func.count()).select_from(ResourceWaiter)) == 0
        assert all(p.finished for p in db.scalars(select(CallPermit)))


@pytest.mark.asyncio
async def test_pooled_clients_are_reused_without_cookie_or_credential_bleed():
    seen, clients = [], []

    def handle(request):
        seen.append(dict(request.headers))
        return httpx.Response(200, headers={"set-cookie": "session=private; Path=/"}, json={})

    pool = HttpClients(capacity=1)
    transport = httpx.MockTransport(handle)
    try:
        for identity, key in (("account-A", "A"), ("account-A", "A"), ("account-B", "B")):
            async with pool.acquire(identity, transport=transport) as client:
                clients.append(client)
                await client.get("https://example.com", headers={"Authorization": "Bearer " + key})
        assert clients[0] is clients[1] and clients[2] is not clients[0]
        assert [r["authorization"] for r in seen] == ["Bearer A", "Bearer A", "Bearer B"]
        assert all("cookie" not in r for r in seen)
    finally:
        await pool.close()
    assert all(c.is_closed for c in clients)
