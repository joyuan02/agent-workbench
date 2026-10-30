"""Bounded SSE assembly. No tool is executed until a validated terminal response."""

import asyncio
import json
import time

from workbench.errors import DomainError
from workbench.policies import MAX_FRAME_BYTES, MAX_TEXT_BYTES, MAX_WIRE_BYTES


class StreamAssembly:
    def __init__(self, protocol):
        self.protocol = protocol
        self.content = ""
        self.reasoning = ""
        self.calls = {}
        self.usage = {}
        self.response_id = None
        self.finish_reason = None
        self.terminal = None
        self.meaningful = False

    def feed(self, raw):
        if raw == "[DONE]":
            if self.protocol == "chat_completions":
                self.terminal = True
            return []
        if len(raw.encode("utf-8")) > MAX_FRAME_BYTES:
            raise DomainError("provider_frame_limit", "单个 SSE 帧超过平台 16 MiB 上限")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError("error frame")
        self.response_id = data.get("id") or self.response_id
        if self.protocol == "responses":
            kind = data.get("type", "")
            if kind in ("response.completed", "response.incomplete", "response.failed"):
                self.terminal = data["response"]
                return [("terminal", "")]
            if kind == "error":
                raise ValueError("error frame")
            if kind == "response.output_text.delta":
                value = data.get("delta", "")
                self.content += value
                self.meaningful |= bool(value)
                return [("content", value)]
            if "reasoning" in kind and kind.endswith(".delta"):
                self.meaningful = True
                return [("thinking", "")]
            if kind in ("response.function_call_arguments.delta", "response.output_item.added"):
                is_tool = (
                    kind.endswith("arguments.delta")
                    or data.get("item", {}).get("type") == "function_call"
                )
                if is_tool:
                    self.meaningful = True
                    return [("tool_pending", "")]
            return []
        if isinstance(data.get("usage"), dict):
            self.usage = data["usage"]
        events = []
        for choice in data.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            self.finish_reason = choice.get("finish_reason") or self.finish_reason
            delta = choice.get("delta", {})
            for key, kind in (("content", "content"), ("reasoning_content", "thinking")):
                value = delta.get(key)
                if isinstance(value, str) and value:
                    self.meaningful = True
                    if key == "content":
                        self.content += value
                    else:
                        self.reasoning += value
                    events.append((kind, value if kind == "content" else ""))
            for fragment in delta.get("tool_calls", []):
                index = fragment["index"]
                if not isinstance(index, int) or not 0 <= index < 8:
                    raise ValueError("invalid tool index")
                self.meaningful = True
                call = self.calls.setdefault(
                    index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                )
                if fragment.get("id"):
                    call["id"] = fragment["id"]
                function = fragment.get("function", {})
                for key in ("name", "arguments"):
                    if isinstance(function.get(key), str):
                        call["function"][key] += function[key]
                events.append(("tool_pending", ""))
        return events

    def check_size(self):
        if len(self.content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise DomainError("delivery_resource_limit", "公开正文超过平台 8 MiB 上限")
        if len(self.reasoning.encode("utf-8")) > MAX_FRAME_BYTES:
            raise DomainError("continuation_resource_limit", "私有续接数据超过平台 16 MiB 上限")

    def result(self):
        if not self.terminal:
            raise DomainError(
                "provider_incomplete", "流式连接在完整结束标记前中断，片段已保存，请手动重试"
            )
        if self.protocol == "responses":
            return self.terminal
        if self.finish_reason not in (
            "stop",
            "tool_calls",
            "length",
            "content_filter",
            "function_call",
        ):
            raise DomainError("provider_incomplete", "模型未提供有效结束原因，片段未作为成果提交")
        if (self.finish_reason == "tool_calls") != bool(self.calls):
            raise ValueError("tool terminal mismatch")
        message = {"role": "assistant", "content": self.content}
        if self.reasoning:
            message["reasoning_content"] = self.reasoning
        if self.calls:
            message["tool_calls"] = [self.calls[i] for i in sorted(self.calls)]
        return {
            "id": self.response_id,
            "usage": self.usage,
            "choices": [{"message": message, "finish_reason": self.finish_reason}],
        }


async def receive_stream(response, config, assembly, observer, started):
    from workbench.channels.stream_lines import bounded_lines

    lines = bounded_lines(response).__aiter__()
    parts = []
    received = 0
    first = None
    while True:
        first_remaining = config.first_response_timeout_seconds - (time.monotonic() - started)
        if first is None and first_remaining <= 0:
            raise DomainError(
                "provider_first_response_timeout", "等待模型首个响应超时；远端是否计费未知", 502
            )
        timeout = config.idle_timeout_seconds if first is not None else first_remaining
        try:
            line = await asyncio.wait_for(anext(lines), timeout)
        except StopAsyncIteration:
            break
        except TimeoutError as exc:
            code = (
                "provider_idle_timeout" if first is not None else "provider_first_response_timeout"
            )
            raise DomainError(
                code, "模型流式响应等待超时；已保留收到的片段，远端是否计费未知", 502
            ) from exc
        received += len(line.encode("utf-8"))
        if received > MAX_WIRE_BYTES:
            raise DomainError("provider_response_limit", "模型传输超过平台 64 MiB 上限")
        if line.startswith(":") and observer:
            await observer({"kind": "heartbeat", "elapsed": time.monotonic() - started})
        if line.startswith("data:"):
            parts.append(line[5:].lstrip(" "))
            if sum(len(p.encode("utf-8")) for p in parts) > MAX_FRAME_BYTES:
                raise DomainError("provider_frame_limit", "单帧超过平台 16 MiB 上限")
        elif not line and parts:
            raw = "\n".join(parts)
            parts = []
            first = first or time.monotonic()
            events = assembly.feed(raw)
            assembly.check_size()
            if observer:
                await observer({"kind": "data", "elapsed": time.monotonic() - started})
                for kind, value in events:
                    await observer(
                        {"kind": kind, "delta": value, "elapsed": time.monotonic() - started}
                    )
            if assembly.terminal:
                break
    # A terminal event must be separated by a blank line; dangling frames are incomplete.
    return assembly.result()
