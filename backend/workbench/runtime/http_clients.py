"""Loop-local, bounded HTTP clients. Authentication is always per request."""

from collections import OrderedDict
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar

import httpx

_pool = ContextVar("workbench_http_pool", default=None)


async def no_cookies(request):
    request.headers.pop("cookie", None)


class HttpClients:
    def __init__(self, capacity=16):
        self.capacity = capacity
        self.clients = OrderedDict()

    @asynccontextmanager
    async def acquire(self, key, **options):
        if key not in self.clients:
            self.clients[key] = [
                httpx.AsyncClient(
                    **options,
                    event_hooks={"request": [no_cookies]},
                    limits=httpx.Limits(
                        max_connections=8, max_keepalive_connections=4, keepalive_expiry=30
                    ),
                ),
                0,
            ]
        record = self.clients[key]
        self.clients.move_to_end(key)
        record[1] += 1
        try:
            yield record[0]
        finally:
            record[1] -= 1
            for identity, value in list(self.clients.items()):
                if len(self.clients) <= self.capacity:
                    break
                if value[1] == 0:
                    del self.clients[identity]
                    await value[0].aclose()

    async def close(self):
        values, self.clients = self.clients, OrderedDict()
        for client, _count in values.values():
            await client.aclose()


@contextmanager
def pool_scope(pool):
    token = _pool.set(pool)
    try:
        yield
    finally:
        _pool.reset(token)


@asynccontextmanager
async def client_for(key, **options):
    current = _pool.get()
    if current is not None:
        async with current.acquire(key, **options) as client:
            yield client
    else:
        async with httpx.AsyncClient(**options) as client:
            yield client
