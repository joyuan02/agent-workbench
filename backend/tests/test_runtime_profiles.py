import asyncio
import json

import httpx
import pytest
from sqlalchemy import select

from tests.test_channels import install_transport
from tests.test_conversations import finish, send, space
from workbench.channels.gate import CallPermit, admit
from workbench.channels.profiles import freeze_effective, resolve_profile
from workbench.channels.requests import build_payload
from workbench.channels.retry import retry_delay
from workbench.channels.schemas import ConnectionConfig
from workbench.channels.transport import _parse, _usage, generate_text
from workbench.errors import Conflict, DomainError
from workbench.runtime.compatibility import validate_retry
from workbench.runtime.usage import normalized
from workbench.runtime.verification import check_delivery


def config(**changes):
    return ConnectionConfig(base_url="https://profile.example/v1", default_model="small", **changes)


def test_profiles_resolve_exact_deployment_and_keep_unknown_unknown():
    value = config(
        model_profiles=[
            {"model": "small", "context_tokens": 8192, "max_output_tokens": 2000},
            {"model": "large", "context_tokens": 1000000, "max_output_tokens": 100000},
        ]
    )
    assert resolve_profile(value, "small")["max_output_tokens"] == 2000
    assert resolve_profile(value, "large")["max_output_tokens"] == 100000
    assert resolve_profile(value, "other")["context_tokens"] is None
    with pytest.raises(DomainError):
        freeze_effective(value, "small", 9000)
    assert freeze_effective(value, "large", 9000)["effective_output_tokens"] == 9000
    # The same model name on a proxy isn't evidence of official deployment limits.
    assert resolve_profile(config(), "kimi-k3")["source"] == "unknown"


def test_parameter_support_is_per_model_not_vendor():
    value = config(
        protocol="responses",
        reasoning_effort="high",
        model_profiles=[{"model": "reasoner", "temperature": False, "reasoning_efforts": ["high"]}],
    )
    payload = build_payload(value, [], "reasoner", 0.3, 12000)
    assert payload["reasoning"] == {"effort": "high"} and "temperature" not in payload
    with pytest.raises(DomainError):
        build_payload(value, [], "other", 0.3, 12000)
    chat = build_payload(config(), [], "small", 0.3, 2000)
    assert "stream_options" not in chat


def test_missing_terminal_and_refusal_never_deliver():
    for reason in (None, "unknown", "length", "content_filter"):
        with pytest.raises(DomainError):
            _parse(
                {"choices": [{"message": {"content": "片段"}, "finish_reason": reason}]},
                "chat_completions",
            )
    with pytest.raises(DomainError) as error:
        _parse(
            {
                "choices": [
                    {"message": {"content": "text", "refusal": "refused"}, "finish_reason": "stop"}
                ]
            },
            "chat_completions",
        )
    assert error.value.code == "provider_refusal"


@pytest.mark.asyncio
async def test_exact_counter_uses_same_native_tools_and_stops_before_generation(monkeypatch):
    seen = []

    def handle(request):
        body = json.loads(request.content)
        seen.append((request.url.path, body))
        assert request.url.path.endswith("/responses/input_tokens")
        assert body["tools"][0]["name"] == "lookup"
        assert body["input"][0]["content"] == "保留完整工具输入"
        return httpx.Response(200, json={"input_tokens": 7800})

    install_transport(monkeypatch, handle)
    value = config(
        protocol="responses",
        context_window_tokens=8192,
        count_input_tokens=True,
        model_profiles=[{"model": "small", "token_counting": "openai_count"}],
    )
    with pytest.raises(DomainError) as error:
        await generate_text(
            value,
            "fake",
            [{"role": "user", "content": "保留完整工具输入"}],
            "small",
            0.3,
            1000,
            [
                {
                    "name": "lookup",
                    "description": "test",
                    "parameters": {"type": "object", "properties": {}},
                }
            ],
        )
    assert error.value.code == "context_budget"
    assert len(seen) == 1 and error.value.details["measurement"]["exact"]


@pytest.mark.asyncio
async def test_account_gate_caps_parallel_calls_across_aliases(client, database):
    value = config(max_concurrent_calls=1)
    running = 0
    peak = 0

    async def call():
        nonlocal running, peak
        async with admit(database, value, "same-fake-key"):
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

    await asyncio.gather(call(), call(), call())
    assert peak == 1
    with database.transaction() as db:
        permits = list(db.scalars(select(CallPermit)))
        assert len(permits) == 3 and all(p.finished for p in permits)
    assert retry_delay({"retry-after": "23"}) == 23


def test_usage_preserves_cache_writes_and_missing_generation():
    usage = _usage(
        {
            "prompt_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 30, "cache_write_tokens": 20},
            "cached_tokens": 30,
        }
    )
    values = normalized(usage)
    assert values["input_tokens"] == 100 and values["output_tokens"] is None
    assert values["cached_tokens"] == 30 and values["cache_write_tokens"] == 20


def test_parameter_only_retry_compatibility():
    old = {
        "agent_config": {
            "instructions": "规则",
            "sop": [],
            "skill_version_ids": [],
            "model": {"model": "A", "provider": "channel", "max_output_tokens": 2000},
        },
        "skills": [],
        "channel": {"config": {"base_url": "https://example.com", "protocol": "responses"}},
    }
    new = json.loads(json.dumps(old))
    new["agent_config"]["model"]["max_output_tokens"] = 9000
    validate_retry(old, new)
    new["agent_config"]["model"]["model"] = "B"
    with pytest.raises(Conflict):
        validate_retry(old, new)


def test_optional_validation_is_separate_from_semantic_truth():
    assert check_delivery("自由 Markdown", [])["status"] == "not_configured"
    rules = [
        {"kind": "required_keys", "keys": ["total"]},
        {"kind": "number_equals", "path": ["total"], "expected": 42},
    ]
    assert check_delivery('{"total":42}', rules)["status"] == "checks_passed"
    with pytest.raises(DomainError):
        check_delivery('{"total":41}', rules)


@pytest.mark.asyncio
async def test_long_output_same_hash_in_storage_download_and_successor(
    client, database, settings, monkeypatch
):
    from hashlib import sha256

    def fingerprint(text):
        return sha256(text.encode("utf-8")).hexdigest()

    from workbench.runtime.providers import ModelResult

    content = "完整策略正文🙂\n" * 40000
    seen = []

    async def complete(self, request):
        seen.append(request)
        if len(seen) == 1:
            return ModelResult(content, {}, "test")
        payload = json.loads(request["messages"][1]["content"])
        assert payload["committed_upstream_artifacts"][0]["content"] == content
        return ModelResult("已读取并完成独立审查正文。", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client, names=("A", "B"))
    execution = send(client, item, "@A 交付，然后 @B 审查")
    await finish(database, settings, [execution["id"]])
    artifacts = client.get("/api/conversations/" + item["id"] + "/artifacts").json()
    assert len(artifacts) == 2
    first = next(a for a in artifacts if a["content_hash"] == fingerprint(content))
    response = client.get("/api/artifacts/" + first["id"] + "/download")
    assert response.text == content
    assert fingerprint(response.text) == first["content_hash"]


def test_agent_save_validates_selected_model_budget(client):
    from tests.test_channels import create_channel, publish

    channel = create_channel(client)
    config = {
        **channel["config"],
        "model_profiles": [
            {"model": "small", "max_output_tokens": 3000},
            {"model": "large", "max_output_tokens": 50000},
        ],
    }
    channel = publish(client, channel, config=config).json()
    body = {
        "name": "输出范围校验",
        "config": {
            "instructions": "完成职责",
            "model": {
                "provider": "channel",
                "channel_id": channel["id"],
                "model": "small",
                "max_output_tokens": 9000,
            },
        },
    }
    assert client.post("/api/agents", json=body).status_code == 422
    body["config"]["model"]["model"] = "large"
    assert client.post("/api/agents", json=body).status_code == 201
