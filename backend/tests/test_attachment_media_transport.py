"""Exercise both native protocols with image input and a private tool turn."""

import json

import httpx
import pytest

from workbench.channels.schemas import ConnectionConfig
from workbench.channels.transport import generate_text


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
async def test_media_tool_roundtrip_does_not_convert_native_continuation(monkeypatch, protocol):
    observed = []

    def handle(request):
        body = json.loads(request.content)
        observed.append(body)
        messages = body["input" if protocol == "responses" else "messages"]
        image = messages[0]["content"][1]
        assert image["type"] == ("input_image" if protocol == "responses" else "image_url")
        if len(observed) == 1:
            if protocol == "responses":
                return httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "output": [
                            {
                                "type": "reasoning",
                                "id": "private",
                                "summary": [],
                                "encrypted_content": "opaque",
                            },
                            {
                                "type": "function_call",
                                "call_id": "read1",
                                "name": "lookup",
                                "arguments": "{}",
                            },
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "reasoning_content": "opaque",
                                "tool_calls": [
                                    {
                                        "id": "read1",
                                        "type": "function",
                                        "function": {"name": "lookup", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ]
                },
            )
        if protocol == "responses":
            assert messages[1]["encrypted_content"] == "opaque"
            assert messages[-1] == {
                "type": "function_call_output",
                "call_id": "read1",
                "output": "frozen evidence",
            }
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "Located evidence"}],
                        }
                    ],
                },
            )
        assert messages[1]["reasoning_content"] == "opaque"
        assert messages[-1]["tool_call_id"] == "read1"
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": "Located evidence"}}]
            },
        )

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        "workbench.channels.transport.httpx.AsyncClient",
        lambda **options: client_type(transport=httpx.MockTransport(handle), **options),
    )
    config = ConnectionConfig(
        base_url="http://127.0.0.1:9999/v1",
        default_model="fake-vision",
        streaming=False,
        protocol=protocol,
        adapter_id="native-media",
        adapter_version="3",
    )
    profile = {"vision": True, "max_images": 2, "tools": True}
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "input_text" if protocol == "responses" else "text",
                    "text": "Inspect selected image",
                },
                {"type": "input_image", "image_url": "data:image/png;base64,AAAA"}
                if protocol == "responses"
                else {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        }
    ]
    tools = [
        {
            "name": "lookup",
            "description": "Read frozen scope",
            "parameters": {"type": "object", "properties": {}},
        }
    ]
    first = await generate_text(
        config, "fake-key", messages, "fake-vision", 0, 500, tools, profile=profile
    )
    messages.extend(first.continuation)
    messages.append(
        {"type": "function_call_output", "call_id": "read1", "output": "frozen evidence"}
        if protocol == "responses"
        else {"role": "tool", "tool_call_id": "read1", "content": "frozen evidence"}
    )
    final = await generate_text(
        config, "fake-key", messages, "fake-vision", 0, 500, tools, profile=profile
    )
    assert final.content == "Located evidence" and len(observed) == 2
    assert final.diagnostics["input_measurement"]["image_tokens"] is None
    assert "base64" not in json.dumps(final.diagnostics)
