"""OpenAI Responses and Chat Completions tool formats, without executing content."""

import json

from workbench.errors import DomainError
from workbench.policies import MAX_FRAME_BYTES


def _arguments(value):
    if not isinstance(value, str) or len(value) > 250000:
        raise ValueError("invalid arguments")
    result = json.loads(value)
    if not isinstance(result, dict):
        raise ValueError("invalid arguments")
    return result


def parse_tools(data: dict, protocol: str) -> tuple[list[dict], list[dict]]:
    if protocol == "responses":
        items = data.get("output", [])
        raw = [item for item in items if item.get("type") == "function_call"]
        if not raw:
            return [], []
        calls = [
            {
                "id": item["call_id"],
                "name": item["name"],
                "arguments": _arguments(item["arguments"]),
            }
            for item in raw
        ]
        continuation = items
    else:
        message = data["choices"][0]["message"]
        raw = message.get("tool_calls", [])
        if not raw:
            return [], []
        if any(item.get("type") != "function" for item in raw):
            raise ValueError("unsupported call")
        calls = [
            {
                "id": item["id"],
                "name": item["function"]["name"],
                "arguments": _arguments(item["function"]["arguments"]),
            }
            for item in raw
        ]
        assistant = {
            "role": "assistant",
            "content": message.get("content") or "",
            "tool_calls": raw,
        }
        # Qwen thinking-mode tool turns require the returned reasoning_content.
        if isinstance(message.get("reasoning_content"), str):
            assistant["reasoning_content"] = message["reasoning_content"]
        continuation = [assistant]
    if len(calls) > 8 or len({c["id"] for c in calls}) != len(calls):
        raise DomainError("tool_call_limit", "模型返回过多或重复的工具调用")
    if any(
        not isinstance(c["id"], str)
        or not c["id"]
        or len(c["id"]) > 150
        or not isinstance(c["name"], str)
        or not c["name"]
        or len(c["name"]) > 100
        for c in calls
    ):
        raise ValueError("invalid call identity")
    if len(json.dumps(continuation, ensure_ascii=False).encode("utf-8")) > MAX_FRAME_BYTES:
        raise DomainError("continuation_resource_limit", "原生工具续接超过平台 16 MiB 资源上限")
    return calls, continuation


def attach_tools(payload: dict, protocol: str, tools: list[dict]):
    if not tools:
        return
    if protocol == "responses":
        payload["tools"] = [{"type": "function", **tool, "strict": False} for tool in tools]
        payload["include"] = ["reasoning.encrypted_content"]
    else:
        payload["tools"] = [{"type": "function", "function": tool} for tool in tools]
    payload["parallel_tool_calls"] = False
