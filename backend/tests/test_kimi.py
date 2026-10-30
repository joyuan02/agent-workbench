import json

import httpx
import pytest

from tests.test_channels import install_transport
from workbench.channels.schemas import ConnectionConfig
from workbench.channels.transport import generate_text
from workbench.errors import DomainError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model,thinking,effort,expected",
    [
        ("kimi-k2.6", False, None, {"thinking": {"type": "disabled"}}),
        ("kimi-k2.6", True, None, {"thinking": {"type": "enabled"}}),
        ("kimi-k2.5", None, None, {}),
        ("kimi-k3", True, "high", {"reasoning_effort": "high"}),
        ("kimi-k2.7-code", None, None, {}),
    ],
)
async def test_kimi_contract_maps_vendor_parameters(monkeypatch, model, thinking, effort, expected):
    received = []

    def handle(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer fake-kimi-key"
        body = json.loads(request.content)
        received.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": "完整策略正文",
                            "reasoning_content": "PRIVATE-REASONING",
                        },
                    }
                ]
            },
        )

    install_transport(monkeypatch, handle)
    config = ConnectionConfig(
        vendor="kimi",
        base_url="https://api.moonshot.cn/v1",
        default_model=model,
        enable_thinking=thinking,
        reasoning_effort=effort,
    )
    result = await generate_text(
        config, "fake-kimi-key", [{"role": "user", "content": "形成策略"}], model, 0.3, 5000
    )
    payload = received[0]
    assert result.content == "完整策略正文"
    assert "PRIVATE-REASONING" not in result.content
    assert "enable_thinking" not in payload and "temperature" not in payload
    assert {k: payload[k] for k in ("thinking", "reasoning_effort") if k in payload} == expected
    assert payload["max_completion_tokens" if model == "kimi-k3" else "max_tokens"] == 5000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model,thinking,effort",
    [("kimi-k3", False, None), ("kimi-k2.7-code", False, None), ("kimi-k2.6", True, "max")],
)
async def test_invalid_kimi_settings_fail_before_network(monkeypatch, model, thinking, effort):
    def handle(request):
        raise AssertionError("invalid config must not be sent")

    install_transport(monkeypatch, handle)
    config = ConnectionConfig(
        vendor="kimi",
        base_url="https://api.moonshot.cn/v1",
        default_model=model,
        enable_thinking=thinking,
        reasoning_effort=effort,
    )
    with pytest.raises(DomainError):
        await generate_text(config, "fake-key", [], model, 0.3, 5000)


@pytest.mark.asyncio
async def test_kimi_reasoning_tool_continuation_is_not_public_output(monkeypatch):
    seen = []

    def handle(request):
        payload = json.loads(request.content)
        seen.append(payload)
        if len(seen) == 1:
            message = {
                "role": "assistant",
                "content": "草稿正文",
                "reasoning_content": "private-continuation",
                "tool_calls": [
                    {
                        "id": "lookup-1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": "{}"},
                    }
                ],
            }
            return httpx.Response(
                200, json={"choices": [{"finish_reason": "tool_calls", "message": message}]}
            )
        assert payload["messages"][1]["reasoning_content"] == "private-continuation"
        assert payload["messages"][-1]["tool_call_id"] == "lookup-1"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "最后正文", "reasoning_content": "private-final"},
                    }
                ]
            },
        )

    install_transport(monkeypatch, handle)
    config = ConnectionConfig(
        vendor="kimi",
        base_url="https://api.moonshot.ai/v1",
        default_model="kimi-k2.6",
        enable_thinking=True,
    )
    messages = [{"role": "user", "content": "查阅资料"}]
    tools = [
        {
            "name": "lookup",
            "description": "read",
            "parameters": {"type": "object", "properties": {}},
        }
    ]
    first = await generate_text(config, "fake-key", messages, "kimi-k2.6", 0.3, 5000, tools)
    assert first.content == "草稿正文" and first.tool_calls
    messages.extend(first.continuation)
    messages.append({"role": "tool", "tool_call_id": "lookup-1", "content": "evidence"})
    final = await generate_text(config, "fake-key", messages, "kimi-k2.6", 0.3, 5000, tools)
    assert final.content == "最后正文" and "private" not in final.content


def test_kimi_channel_is_configurable_and_secret_is_not_returned(client):
    result = client.post(
        "/api/channels",
        json={
            "name": "Kimi",
            "config": {
                "vendor": "kimi",
                "protocol": "chat_completions",
                "base_url": "https://api.moonshot.cn/v1",
                "default_model": "kimi-k2.6",
                "enable_thinking": False,
                "send_temperature": False,
            },
            "api_key": "fake-kimi-key",
        },
    )
    assert result.status_code == 201 and result.json()["config"]["vendor"] == "kimi"
    assert "fake-kimi-key" not in result.text
    invalid = client.post(
        "/api/channels",
        json={
            "name": "Kimi",
            "config": {
                "vendor": "kimi",
                "protocol": "responses",
                "base_url": "https://api.moonshot.cn/v1",
                "default_model": "kimi-k2.6",
            },
            "api_key": "fake-key",
        },
    )
    assert invalid.status_code == 422
