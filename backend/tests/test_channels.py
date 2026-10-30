import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from tests.conftest import drain
from workbench.channels.credentials import CredentialVault
from workbench.channels.models import ChannelVersion
from workbench.channels.service import resolve_connection, snapshot_channel
from workbench.errors import DomainError
from workbench.runtime.models import StepAttempt


def channel_body(**changes):
    value = {
        "name": "Qwen connection",
        "config": {
            "vendor": "qwen",
            "protocol": "chat_completions",
            "base_url": "https://qwen.example/compatible-mode/v1",
            "default_model": "qwen-test",
            "enable_thinking": False,
        },
        "api_key": "test-channel-key",
        "enabled": True,
    }
    value.update(changes)
    return value


def create_channel(client, **changes):
    response = client.post("/api/channels", json=channel_body(**changes))
    assert response.status_code == 201, response.text
    return response.json()


def publish(client, channel, **changes):
    body = {
        "name": channel["name"],
        "config": channel["config"],
        "enabled": channel["enabled"],
        "expected_revision": channel["revision"],
        **changes,
    }
    return client.post(f"/api/channels/{channel['id']}/versions", json=body)


def install_transport(monkeypatch, handle):
    import inspect

    from tests.stream_helpers import sse_response

    async def streaming_handle(request):
        response = handle(request)
        if inspect.isawaitable(response):
            response = await response
        return sse_response(request, response)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "workbench.channels.transport.httpx.AsyncClient",
        lambda **options: real_client(transport=httpx.MockTransport(streaming_handle), **options),
    )


def test_credentials_are_encrypted_and_never_in_public_descriptions(client, database, settings):
    channel = create_channel(client)
    assert channel["has_credential"]
    assert "test-channel-key" not in json.dumps(channel)
    with database.transaction() as session:
        version = session.get(ChannelVersion, channel["version_id"])
        assert version.encrypted_api_key and "test-channel-key" not in version.encrypted_api_key
        assert (
            CredentialVault(settings).decrypt(channel["id"], version.encrypted_api_key)
            == "test-channel-key"
        )
    assert "test-channel-key" not in client.get("/api/channels").text
    assert client.get("/api/health").json()["ready_channels"] == 1
    invalid = client.post("/api/channels", json=channel_body(api_key="sensitive key invalid"))
    assert invalid.status_code == 422
    assert "sensitive key invalid" not in invalid.text
    assert "input" not in invalid.json()["detail"][0]


def test_key_rotation_preserves_pinned_runs_and_disable_blocks_every_version(
    client, database, settings
):
    channel = create_channel(client)
    with database.transaction() as session:
        original = snapshot_channel(session, channel["id"])
    updated = publish(client, channel, api_key="replacement-key").json()
    assert updated["revision"] == 2
    with database.transaction() as session:
        assert resolve_connection(session, original, settings).api_key == "test-channel-key"
        latest = snapshot_channel(session, channel["id"])
        assert resolve_connection(session, latest, settings).api_key == "replacement-key"
    assert publish(client, channel).status_code == 409
    disabled = publish(client, updated, enabled=False)
    assert disabled.status_code == 201
    with database.transaction() as session, pytest.raises(DomainError) as error:
        resolve_connection(session, original, settings)
    assert error.value.code == "channel_disabled"
    assert client.get("/api/health").json()["ready_channels"] == 0


def test_changing_endpoint_requires_explicit_credential_reentry(client):
    channel = create_channel(client)
    changed = {**channel["config"], "base_url": "https://another.example/v1"}
    rejected = publish(client, channel, config=changed)
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "credential_reentry_required"
    assert publish(client, channel, config=changed, api_key="new-key").status_code == 201


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://key:secret@example.com/v1",
        "https://example.com/v1?api_key=secret",
        "https://example.com/v1#secret",
        "http://remote.example/v1",
        "https://example.com/v1/chat/completions",
        "https://example.com/v1/responses",
        "file:///etc/passwd",
        "https://example.com\\@evil.example/v1",
    ],
)
def test_invalid_endpoints_cannot_receive_credentials(client, endpoint):
    body = channel_body()
    body["config"]["base_url"] = endpoint
    assert client.post("/api/channels", json=body).status_code == 422


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
def test_probe_uses_real_protocol_and_retains_only_safe_usage(client, monkeypatch, protocol):
    received = []

    def handle(request):
        body = json.loads(request.content)
        received.append((request, body))
        if protocol == "responses":
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {"type": "reasoning", "summary": []},
                        {"type": "message", "content": [{"type": "output_text", "text": "OK"}]},
                    ],
                    "usage": {"input_tokens": 4, "output_tokens": 1},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 1},
            },
        )

    install_transport(monkeypatch, handle)
    body = channel_body()
    body["config"].update(
        protocol=protocol,
        enable_thinking=None if protocol == "responses" else False,
        send_temperature=False,
        token_parameter="max_completion_tokens",
    )
    channel = create_channel(client, **body)
    result = client.post(f"/api/channels/{channel['id']}/test", json={"expected_revision": 1})
    assert result.status_code == 200 and result.json()["ok"]
    request, sent = received[0]
    assert request.headers["Authorization"] == "Bearer test-channel-key"
    assert "temperature" not in sent
    assert request.url.path.endswith(
        "/responses" if protocol == "responses" else "/chat/completions"
    )
    if protocol == "responses":
        assert sent["store"] is False
        assert "previous_response_id" not in sent and "conversation" not in sent
        assert sent["max_output_tokens"] == 128
    else:
        assert sent["enable_thinking"] is False
        assert sent["max_completion_tokens"] == 128 and "max_tokens" not in sent
    assert "test-channel-key" not in result.text
    assert client.get("/api/channels").json()[0]["last_test"]["ok"]


@pytest.mark.parametrize(
    "status,body",
    [
        (401, {"error": "test-channel-key"}),
        (302, {}),
        (200, {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]}),
        (200, {"choices": [{"message": {"content": ""}}]}),
    ],
)
def test_failed_probe_never_reports_success_or_echoes_provider_body(
    client, monkeypatch, status, body
):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(status, json=body, headers={"Location": "https://evil.example"})

    install_transport(monkeypatch, handle)
    channel = create_channel(client)
    result = client.post(f"/api/channels/{channel['id']}/test", json={"expected_revision": 1})
    assert result.status_code == 200 and result.json()["ok"] is False
    assert "test-channel-key" not in result.text
    assert len(requests) == 1


def test_local_no_auth_connection_does_not_create_or_send_a_key(client, monkeypatch, settings):
    received = []

    def handle(request):
        received.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    install_transport(monkeypatch, handle)
    body = channel_body(api_key=None)
    body["config"].update(base_url="http://127.0.0.1:9090/v1", requires_api_key=False)
    channel = create_channel(client, **body)
    assert not channel["has_credential"]
    assert not settings.credential_key_file.exists()
    assert client.post(f"/api/channels/{channel['id']}/test", json={"expected_revision": 1}).json()[
        "ok"
    ]
    assert "authorization" not in received[0].headers


def test_vault_fails_closed_for_wrong_key_or_other_channel(settings):
    vault = CredentialVault(settings)
    encrypted = vault.encrypt("channel-a", "private-key")
    with pytest.raises(DomainError):
        vault.decrypt("channel-b", encrypted)
    changed = settings.model_copy(
        update={"credential_key": SecretStr(Fernet.generate_key().decode())}
    )
    with pytest.raises(DomainError) as error:
        CredentialVault(changed).decrypt("channel-a", encrypted)
    assert error.value.code == "credential_unavailable"
    assert "private-key" not in str(error.value)


def test_concurrent_first_credentials_share_one_complete_key(settings):
    def encrypt(index):
        return CredentialVault(settings).encrypt(str(index), f"secret-{index}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        values = list(pool.map(encrypt, range(16)))
    for index, value in enumerate(values):
        assert CredentialVault(settings).decrypt(str(index), value) == f"secret-{index}"


def create_agent(client, channel, model=""):
    response = client.post(
        "/api/agents",
        json={
            "name": channel["name"],
            "config": {
                "instructions": "只依据给定资料独立判断。",
                "model": {
                    "provider": "channel",
                    "channel_id": channel["id"],
                    "model": model,
                },
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_mixed_channels_execute_parallel_branches_with_isolated_inputs(
    client, database, settings, monkeypatch
):
    requests = []
    active = 0
    max_active = 0

    async def handle(request):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.03)
        body = json.loads(request.content)
        messages = body.get("messages", body.get("input"))
        phase = json.loads(messages[-1]["content"])["phase"]
        requests.append((str(request.url), request.headers["Authorization"], body, phase))
        active -= 1
        content = body["model"] + "-" + phase + "-private-output"
        if request.url.path.endswith("/responses"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": content}]}
                    ],
                    "usage": {"input_tokens": 11},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 9, "secret": "test-channel-key"},
            },
        )

    install_transport(monkeypatch, handle)
    qwen = create_channel(client)
    gpt = create_channel(
        client,
        name="GPT connection",
        api_key="gpt-key",
        config={
            "vendor": "openai",
            "protocol": "responses",
            "base_url": "https://gpt.example/v1",
            "default_model": "gpt-test",
            "send_temperature": False,
        },
    )
    agents = [
        create_agent(client, qwen),
        create_agent(client, gpt),
        create_agent(client, qwen, "synth-test"),
    ]
    issue = client.post(
        "/api/issues",
        json={
            "title": "Mixed channels",
            "config": {
                "goal": "独立论证，再综合",
                "mode": "independent",
                "participants": [
                    {
                        "slot": f"expert-{i}",
                        "agent_version_id": agent["version_id"],
                        "responsibility": "独立分析",
                    }
                    for i, agent in enumerate(agents)
                ],
            },
        },
    ).json()
    preview = client.post("/api/run-previews", json={"issue_ids": [issue["id"]]}).json()
    updated = publish(
        client,
        qwen,
        config={**qwen["config"], "default_model": "changed-model"},
        api_key="changed-key",
    ).json()
    stale = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]], "preview_hash": preview["plan_hash"]},
        headers={"Idempotency-Key": "stale-preview"},
    )
    assert stale.status_code == 409
    # Start a snapshot, then rotate the key/model again before the worker executes it.
    workflow = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "mixed"},
    ).json()
    assert (
        publish(
            client,
            updated,
            config={**updated["config"], "default_model": "future-model"},
            api_key="future-key",
        ).status_code
        == 201
    )
    drain(database, settings, workflow["id"])
    result = client.get(f"/api/workflow-runs/{workflow['id']}").json()
    assert result["status"] == "succeeded" and result["used_calls"] == 3
    assert max_active == 2
    assert len(requests) == 3
    assert {body["model"] for _, _, body, _ in requests} == {
        "changed-model",
        "gpt-test",
        "synth-test",
    }
    for url, key, body, phase in requests:
        assert key == ("Bearer gpt-key" if "gpt.example" in url else "Bearer changed-key")
        if phase == "independent":
            assert "private-output" not in json.dumps(body)
        else:
            assert "changed-model-independent-private-output" in json.dumps(body)
            assert "gpt-test-independent-private-output" in json.dumps(body)
    context = client.get(f"/api/issue-runs/{result['runs'][0]['id']}/context").text
    for secret in ("test-channel-key", "changed-key", "future-key", "gpt-key", "encrypted_api_key"):
        assert secret not in context and secret not in json.dumps(result)
    with database.transaction() as session:
        attempts = list(session.scalars(select(StepAttempt)))
        assert len(attempts) == 3
        assert all("secret" not in attempt.usage for attempt in attempts)
