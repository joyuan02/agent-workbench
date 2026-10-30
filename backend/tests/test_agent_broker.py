import json
import time

import httpx
import pytest
from starlette.requests import Request

from workbench.errors import DomainError
from workbench.sandbox_gateway.agent_broker import AgentBroker


def request(token, body=None, method="POST"):
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": json.dumps(body or {}).encode(), "more_body": False}

    return Request(
        {
            "type": "http",
            "method": method,
            "path": "/",
            "query_string": b"",
            "headers": [(b"authorization", ("Bearer " + token).encode())],
        },
        receive,
    )


@pytest.mark.asyncio
async def test_agent_key_encrypted_and_executions_only_receive_ephemeral_tokens(tmp_path):
    broker = AgentBroker(tmp_path, 8092)
    try:
        initial = broker.status()
        assert not initial["configured"]
        status = broker.save("OWN_TEST_API_SECRET_123456789", "owned-model", initial["revision"])
        assert status["configured"] and not status["authentication_tested"]
        assert b"OWN_TEST_API_SECRET" not in (tmp_path / "agent-credential.enc").read_bytes()
        issued = broker.issue("own-operation", 60)
        assert "OWN_TEST_API_SECRET" not in str(issued)
        assert issued["environment"]["CODEX_API_KEY"] != "OWN_TEST_API_SECRET_123456789"
        assert broker.revoke("own-operation") == {"broker_model_requests": 0}
        with pytest.raises(DomainError, match="已变化"):
            broker.save(None, "changed", "initial")
        assert broker.status()["model"] == "owned-model"
    finally:
        await broker.close()


@pytest.mark.asyncio
async def test_proxy_restricts_scope_continuations_expiry_and_keeps_real_key_outside_executor(
    tmp_path,
):
    broker = AgentBroker(tmp_path, 8092)
    broker.save("OWN_TEST_API_SECRET_123456789", "", "initial")
    await broker.client.aclose()
    seen = []

    async def handle(req):
        seen.append(req)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=b'data: {"type":"response.created","response":{"id":"resp-own"}}\n\ndata: {"type":"response.completed"}\n\n',
        )

    broker.client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    token = broker.issue("operation", 60)["environment"]["CODEX_API_KEY"]
    try:
        for endpoint, payload in [
            ("files", {}),
            ("responses", {"previous_response_id": "resp-other"}),
        ]:
            with pytest.raises(DomainError) as failure:
                await broker.forward(token, endpoint, request(token, payload))
            assert failure.value.status == 403
        response = await broker.forward(
            token, "responses", request(token, {"model": "owned-model"})
        )
        body = b"".join([chunk async for chunk in response.body_iterator])
        assert b"resp-own" in body
        assert str(seen[0].url) == "https://api.openai.com/v1/responses"
        assert seen[0].headers["authorization"] == "Bearer OWN_TEST_API_SECRET_123456789"
        continuation = await broker.forward(
            token, "responses", request(token, {"previous_response_id": "resp-own"})
        )
        _ = [chunk async for chunk in continuation.body_iterator]
        broker.tokens[token]["expires"] = time.monotonic() - 1
        with pytest.raises(DomainError) as failure:
            await broker.forward(token, "responses", request(token))
        assert failure.value.status == 403
        assert broker.revoke("operation")["broker_model_requests"] == 2
    finally:
        await broker.close()


@pytest.mark.asyncio
async def test_provider_error_never_echoes_actual_api_key(tmp_path):
    broker = AgentBroker(tmp_path, 8092)
    broker.save("OWN_TEST_API_SECRET_123456789", "", "initial")
    await broker.client.aclose()
    broker.client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                401, json={"error": {"message": "OWN_TEST_API_SECRET_123456789"}}
            )
        )
    )
    try:
        token = broker.issue("operation", 60)["environment"]["CODEX_API_KEY"]
        response = await broker.forward(token, "responses", request(token))
        assert response.status_code == 401 and b"OWN_TEST_API_SECRET" not in response.body
        assert broker.tokens[token]["active"] == 0
    finally:
        await broker.close()
