import asyncio
import json

import httpx
import pytest

from tests.test_channels import install_transport
from workbench.channels.schemas import ConnectionConfig
from workbench.channels.transport import generate_text
from workbench.errors import DomainError


def frame(data):
    return (
        "data: "
        + (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))
        + "\n\n"
    ).encode()


class Fragments(httpx.AsyncByteStream):
    def __init__(self, payload, *, delay=0, pieces=1):
        self.payload, self.delay, self.pieces = payload, delay, pieces

    async def __aiter__(self):
        for offset in range(0, len(self.payload), self.pieces):
            if self.delay:
                await asyncio.sleep(self.delay)
            yield self.payload[offset : offset + self.pieces]


def config(**kwargs):
    return ConnectionConfig(base_url="https://stream.example/v1", default_model="test", **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("vendor", ["openai", "qwen", "kimi", "compatible"])
async def test_utf8_chunk_boundaries_usage_empty_choices_and_private_reasoning(monkeypatch, vendor):
    payload = frame({"choices": [{"delta": {"reasoning_content": "PRIVATE"}}]})
    payload += frame({"choices": [{"delta": {"content": "正文🙂"}}]})
    payload += frame({"choices": [{"delta": {"content": "继续"}, "finish_reason": "stop"}]})
    payload += frame(
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 11,
                "completion_tokens": 7,
                "prompt_tokens_details": {"cached_tokens": 3},
                "secret": "hidden",
            },
        }
    ) + frame("[DONE]")
    seen = []

    def handle(request):
        body = json.loads(request.content)
        assert body["stream"] and body["stream_options"]["include_usage"]
        return httpx.Response(
            200,
            stream=Fragments(payload),
            headers={"content-type": "text/event-stream", "msh-request-id": "req-123"},
        )

    install_transport(monkeypatch, handle)

    async def observe(event):
        seen.append(event)

    result = await generate_text(
        config(vendor=vendor, stream_usage=True), "key", [], "test", 0.2, 1000, observer=observe
    )
    assert result.content == "正文🙂继续"
    assert result.usage["prompt_tokens_details"]["cached_tokens"] == 3
    assert result.diagnostics["request_id"] == "req-123"
    assert "PRIVATE" not in json.dumps(seen) and "hidden" not in str(result)
    assert any(e["kind"] == "thinking" for e in seen)


@pytest.mark.asyncio
async def test_tool_fragments_are_parsed_only_after_done_and_preserve_reasoning(monkeypatch):
    chunks = [
        {"reasoning_content": "PRIVATE"},
        {
            "tool_calls": [
                {"index": 0, "id": "call-1", "function": {"name": "lookup", "arguments": '{"id":'}}
            ]
        },
        {"tool_calls": [{"index": 0, "function": {"arguments": '"S1"}'}}]},
    ]
    payload = b"".join(frame({"choices": [{"delta": c}]}) for c in chunks)
    payload += frame({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}) + frame("[DONE]")
    install_transport(
        monkeypatch,
        lambda r: httpx.Response(
            200, content=payload, headers={"content-type": "text/event-stream"}
        ),
    )
    result = await generate_text(config(), "key", [], "test", 0.2, 1000)
    assert result.tool_calls[0]["arguments"] == {"id": "S1"}
    assert result.continuation[0]["reasoning_content"] == "PRIVATE"
    assert "PRIVATE" not in result.content


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", [False, True])
async def test_openai_typed_events_require_completed_response_and_keep_opaque_items(
    monkeypatch, terminal
):
    output = [
        {"type": "reasoning", "encrypted_content": "opaque", "summary": []},
        {"type": "function_call", "call_id": "c-1", "name": "lookup", "arguments": "{}"},
    ]
    payload = frame({"type": "response.output_text.delta", "delta": "正文"})
    if terminal:
        payload += frame(
            {
                "type": "response.completed",
                "response": {"id": "resp-1", "status": "completed", "output": output},
            }
        )
    install_transport(
        monkeypatch,
        lambda r: httpx.Response(
            200, stream=Fragments(payload, pieces=5), headers={"content-type": "text/event-stream"}
        ),
    )
    if terminal:
        result = await generate_text(config(protocol="responses"), "key", [], "test", 0.2, 1000)
        assert result.continuation[0]["encrypted_content"] == "opaque"
    else:
        with pytest.raises(DomainError) as caught:
            await generate_text(config(protocol="responses"), "key", [], "test", 0.2, 1000)
        assert caught.value.details["partial_response"] == "正文"
        assert caught.value.details["meaningful_output"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tail", [b"", frame({"error": {"message": "secret-key"}}), frame("[DONE]")]
)
async def test_missing_done_error_and_output_limit_preserve_partial_without_success(
    monkeypatch, tail
):
    reason = "length" if tail == frame("[DONE]") else "stop"
    payload = (
        frame({"choices": [{"delta": {"content": "未完成正文"}, "finish_reason": reason}]}) + tail
    )
    install_transport(
        monkeypatch,
        lambda r: httpx.Response(
            200, content=payload, headers={"content-type": "text/event-stream"}
        ),
    )
    with pytest.raises(DomainError) as caught:
        await generate_text(config(), "secret-key", [], "test", 0.2, 1000)
    assert caught.value.details["partial_response"] == "未完成正文"
    assert caught.value.details["meaningful_output"]
    assert "secret-key" not in str(caught.value.details)


@pytest.mark.asyncio
async def test_unsupported_stream_is_not_silently_sent_again(monkeypatch):
    calls = []

    def handle(request):
        calls.append(request)
        # Raw JSON with SSE requested deliberately bypasses conversion fixture.
        return httpx.Response(200, content=b"{}", headers={"content-type": "text/plain"})

    install_transport(monkeypatch, handle)
    with pytest.raises(DomainError) as caught:
        await generate_text(config(), "key", [], "test", 0.2, 1000)
    assert caught.value.code == "provider_stream_unsupported" and len(calls) == 1


@pytest.mark.asyncio
async def test_total_deadline_beats_endless_heartbeat(monkeypatch):
    class Heartbeats(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.1)
                yield b": heartbeat\n\n"

    install_transport(
        monkeypatch,
        lambda r: httpx.Response(
            200, stream=Heartbeats(), headers={"content-type": "text/event-stream"}
        ),
    )
    with pytest.raises(DomainError) as caught:
        await generate_text(
            config(total_timeout_seconds=1, first_response_timeout_seconds=5),
            "key",
            [],
            "test",
            0.2,
            1000,
        )
    assert caught.value.code == "provider_timeout"


@pytest.mark.asyncio
async def test_first_response_deadline_ignores_heartbeat(monkeypatch):
    class Heartbeats(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.1)
                yield b": ping\n\n"

    install_transport(
        monkeypatch,
        lambda r: httpx.Response(
            200, stream=Heartbeats(), headers={"content-type": "text/event-stream"}
        ),
    )
    with pytest.raises(DomainError) as caught:
        await generate_text(
            config(first_response_timeout_seconds=1, total_timeout_seconds=5),
            "key",
            [],
            "test",
            0.2,
            1000,
        )
    assert caught.value.code == "provider_first_response_timeout"


@pytest.mark.asyncio
async def test_idle_deadline_after_content_preserves_public_partial(monkeypatch):
    class IdleAfterText(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield frame({"choices": [{"delta": {"content": "已有正文"}}]})
            await asyncio.sleep(3)

    install_transport(
        monkeypatch,
        lambda r: httpx.Response(
            200, stream=IdleAfterText(), headers={"content-type": "text/event-stream"}
        ),
    )
    with pytest.raises(DomainError) as caught:
        await generate_text(
            config(idle_timeout_seconds=1, first_response_timeout_seconds=5),
            "key",
            [],
            "test",
            0.2,
            1000,
        )
    assert caught.value.code == "provider_idle_timeout"
    assert (
        caught.value.details["partial_response"] == "已有正文"
        and caught.value.details["meaningful_output"]
    )
