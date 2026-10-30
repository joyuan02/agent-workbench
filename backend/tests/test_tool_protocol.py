import json

import httpx
import pytest

from workbench.channels.schemas import ConnectionConfig
from workbench.channels.transport import generate_text


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
async def test_tool_call_and_result_round_trip_preserves_protocol_and_reasoning(
    monkeypatch, protocol
):
    observed = []

    def handle(request):
        body = json.loads(request.content)
        observed.append(body)
        if len(observed) == 1:
            if protocol == "responses":
                assert body["tools"][0]["name"] == "lookup"
                return httpx.Response(
                    200,
                    json={
                        "status": "completed",
                        "output": [
                            {
                                "type": "reasoning",
                                "id": "rs-1",
                                "summary": [],
                                "encrypted_content": "encrypted-state",
                            },
                            {
                                "type": "function_call",
                                "call_id": "call-1",
                                "name": "lookup",
                                "arguments": '{"id":"x"}',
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
                                "reasoning_content": "reasoning-for-continuation",
                                "tool_calls": [
                                    {
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {"name": "lookup", "arguments": '{"id":"x"}'},
                                    }
                                ],
                            },
                        }
                    ]
                },
            )
        if protocol == "responses":
            assert body["input"][1]["encrypted_content"] == "encrypted-state"
            assert body["input"][-1]["type"] == "function_call_output"
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "Done"}]}
                    ],
                },
            )
        assert body["messages"][1]["reasoning_content"] == "reasoning-for-continuation"
        assert body["messages"][-1]["tool_call_id"] == "call-1"
        return httpx.Response(
            200, json={"choices": [{"finish_reason": "stop", "message": {"content": "Done"}}]}
        )

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        "workbench.channels.transport.httpx.AsyncClient",
        lambda **options: client_type(transport=httpx.MockTransport(handle), **options),
    )
    config = ConnectionConfig(
        streaming=False,
        base_url="http://127.0.0.1:9010/v1",
        default_model="test",
        protocol=protocol,
    )
    tools = [
        {
            "name": "lookup",
            "description": "Lookup",
            "parameters": {"type": "object", "properties": {"id": {"type": "string"}}},
        }
    ]
    messages = [{"role": "user", "content": "Lookup x"}]
    first = await generate_text(config, "test-key", messages, "test", 0.3, 300, tools)
    assert first.tool_calls[0]["arguments"] == {"id": "x"}
    messages.extend(first.continuation)
    messages.append(
        {"type": "function_call_output", "call_id": "call-1", "output": "found"}
        if protocol == "responses"
        else {"role": "tool", "tool_call_id": "call-1", "content": "found"}
    )
    result = await generate_text(config, "test-key", messages, "test", 0.3, 300, tools)
    assert result.content == "Done" and not result.tool_calls
