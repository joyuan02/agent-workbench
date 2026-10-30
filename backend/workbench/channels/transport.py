"""Stateless text protocols shared by channel checks and actual task execution."""

import asyncio
import re
import time
from dataclasses import dataclass, field

import httpx

from workbench.channels.schemas import ConnectionConfig, is_loopback_endpoint
from workbench.channels.tool_protocol import parse_tools
from workbench.errors import DomainError
from workbench.policies import MAX_TEXT_BYTES, MAX_WIRE_BYTES


async def generate_text(
    config,
    api_key,
    messages,
    model,
    temperature,
    max_output_tokens,
    tools=None,
    observer=None,
    profile=None,
):
    from workbench.channels.adapters import resolve_adapter

    adapter = resolve_adapter(config)
    return await adapter.invoke(
        config,
        api_key,
        messages,
        model,
        temperature,
        max_output_tokens,
        tools,
        observer=observer,
        profile=profile,
    )


@dataclass(frozen=True)
class Completion:
    content: str
    usage: dict
    tool_calls: tuple = ()
    continuation: tuple = ()
    protocol: str = "chat_completions"
    diagnostics: dict = field(default_factory=dict)


def _usage(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    result = {
        key: number
        for key, number in value.items()
        if key
        in {
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "prompt_tokens",
            "completion_tokens",
            "cached_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "reasoning_tokens",
        }
        and isinstance(number, int)
        and not isinstance(number, bool)
        and number >= 0
    }
    for detail_field in (
        "input_tokens_details",
        "prompt_tokens_details",
        "output_tokens_details",
        "completion_tokens_details",
    ):
        detail = value.get(detail_field)
        if isinstance(detail, dict):
            result[detail_field] = {
                k: n
                for k, n in detail.items()
                if k
                in ("cached_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
                and isinstance(n, int)
                and not isinstance(n, bool)
                and n >= 0
            }
    return result


def safe_id(value):
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,160}", value)
        else None
    )


def _parse(data: dict, protocol: str, metadata=None) -> Completion:
    usage = _usage(data.get("usage"))
    diagnostics = {**(metadata or {}), "response_id": safe_id(data.get("id")), "protocol": protocol}
    if protocol == "responses":
        content = "\n".join(
            part["text"]
            for item in data.get("output", [])
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text" and isinstance(part.get("text"), str)
        )
        reason = (data.get("incomplete_details") or {}).get("reason") or data.get("status")
        incomplete = data.get("status") != "completed"
    else:
        choice = data["choices"][0]
        reason = choice.get("finish_reason")
        content = choice["message"].get("content")
        incomplete = reason not in ("stop", "tool_calls")
        if not incomplete and (
            (reason == "tool_calls") != bool(choice["message"].get("tool_calls"))
        ):
            incomplete = True
    refusal = (
        any(
            p.get("type") == "refusal"
            for i in data.get("output", [])
            if isinstance(i, dict)
            for p in i.get("content", [])
            if isinstance(p, dict)
        )
        if protocol == "responses"
        else bool(choice["message"].get("refusal"))
    )
    if refusal:
        raise DomainError(
            "provider_refusal",
            "模型未交付正文，返回了拒绝响应",
            details={"diagnostics": diagnostics, "usage": usage},
        )
    diagnostics["finish_reason"] = safe_id(reason)
    if incomplete:
        code, message = {
            "length": (
                "provider_output_limit",
                "模型输出达到 token 上限，回复尚未完成；提高该智能体输出上限后重试",
            ),
            "max_output_tokens": (
                "provider_output_limit",
                "模型输出达到 token 上限，回复尚未完成；提高该智能体输出上限后重试",
            ),
            "content_filter": (
                "provider_content_filter",
                "模型服务因内容限制停止输出，请调整输入后重试",
            ),
            "function_call": (
                "provider_tool_protocol",
                "模型使用了未支持的旧版工具协议，请检查运行时协议",
            ),
        }.get(reason, ("provider_incomplete", "模型响应未完成，已有片段未作为成功成果提交"))
        raise DomainError(
            code,
            message,
            details={
                "diagnostics": diagnostics,
                "usage": usage,
                "partial_response": content if isinstance(content, str) else "",
            },
        )
    if isinstance(content, str) and len(content.encode("utf-8")) > MAX_TEXT_BYTES:
        raise DomainError("delivery_resource_limit", "正文超过平台 8 MiB 上限，已停止本次请求")
    calls, continuation = parse_tools(data, protocol)
    if calls:
        return Completion(
            content if isinstance(content, str) else "",
            usage,
            tuple(calls),
            tuple(continuation),
            protocol,
            diagnostics,
        )
    if not isinstance(content, str) or not content.strip():
        raise DomainError(
            "provider_empty_output",
            "模型返回空文本，未交付成果",
            details={"diagnostics": diagnostics, "usage": usage},
        )
    return Completion(content, usage, protocol=protocol, diagnostics=diagnostics)


async def native_generate_text(
    config: ConnectionConfig,
    api_key: str,
    messages: list[dict],
    model: str,
    temperature: float,
    max_output_tokens: int,
    tools: list[dict] | None = None,
    observer=None,
    profile=None,
) -> Completion:
    from workbench.channels.requests import build_payload

    payload = build_payload(
        config, messages, model, temperature, max_output_tokens, tools, profile=profile
    )
    path = "/responses" if config.protocol == "responses" else "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    from workbench.channels.streaming import StreamAssembly, receive_stream

    assembly = StreamAssembly(config.protocol)
    from workbench.common import fingerprint

    metadata = {
        "protocol": config.protocol,
        "streaming": config.streaming,
        "request_hash": fingerprint(payload),
        "adapter_version": f"{config.adapter_id}/{config.adapter_version}",
        "profile_hash": (profile or {}).get("profile_hash"),
    }
    started = time.monotonic()
    try:
        if observer:
            await observer({"kind": "connecting", "elapsed": 0, "request_sent": False})
        async with asyncio.timeout(config.total_timeout_seconds):
            from workbench.runtime.http_clients import client_for

            async with client_for(
                fingerprint({"connection": config.model_dump(), "credential": api_key}),
                timeout=httpx.Timeout(
                    config.first_response_timeout_seconds
                    if config.streaming
                    else config.timeout_seconds,
                    connect=config.connect_timeout_seconds,
                ),
                follow_redirects=False,
                trust_env=not is_loopback_endpoint(config.base_url),
            ) as client:
                from workbench.channels.counting import preflight

                metadata["input_measurement"] = await preflight(
                    client, config, headers, payload, profile
                )
                if observer:
                    await observer(
                        {
                            "kind": "connecting",
                            "elapsed": time.monotonic() - started,
                            "request_sent": True,
                        }
                    )
                metadata["request_sent"] = True
                async with client.stream(
                    "POST", config.base_url + path, headers=headers, json=payload
                ) as response:
                    metadata["input_submitted"] = True
                    if observer:
                        await observer(
                            {
                                "kind": "connecting",
                                "elapsed": time.monotonic() - started,
                                "input_submitted": True,
                            }
                        )
                    metadata.update(
                        http_status=response.status_code,
                        request_id=safe_id(
                            response.headers.get("x-request-id")
                            or response.headers.get("request-id")
                            or response.headers.get("msh-request-id")
                        ),
                    )
                    if not 200 <= response.status_code < 300:
                        from workbench.channels.retry import retry_delay

                        metadata["retry_after_seconds"] = retry_delay(response.headers)
                        transient = response.status_code == 429 or response.status_code >= 500
                        raise DomainError(
                            "provider_error",
                            f"模型服务返回 HTTP {response.status_code}",
                            502 if transient else 422,
                            details={
                                "diagnostics": metadata,
                                "retry_safe": response.status_code in (429, 503),
                            },
                        )
                    if config.streaming:
                        if "text/event-stream" not in response.headers.get("content-type", ""):
                            raise DomainError(
                                "provider_stream_unsupported",
                                "通道未返回 SSE 流；可在运行时关闭流式后手动重试",
                                422,
                            )
                        data = await receive_stream(response, config, assembly, observer, started)
                    else:
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > MAX_WIRE_BYTES:
                                raise DomainError(
                                    "provider_response_limit", "模型传输超过平台 64 MiB 上限"
                                )
                        import json

                        data = json.loads(body)
                    metadata["elapsed_seconds"] = round(time.monotonic() - started, 3)
                    result = _parse(data, config.protocol, metadata)
                    if observer:
                        await observer(
                            {
                                "kind": "complete",
                                "content": result.content,
                                "usage": result.usage,
                                "elapsed": time.monotonic() - started,
                            }
                        )
                    return result
    except (httpx.TimeoutException, TimeoutError) as exc:
        code = (
            "provider_connect_timeout"
            if isinstance(exc, httpx.ConnectTimeout)
            else "provider_timeout"
        )
        error = DomainError(
            code,
            "模型请求超时；远端是否计费未知，可手动重试此节点",
            502,
            details={"retry_safe": isinstance(exc, httpx.ConnectTimeout)},
        )
    except httpx.HTTPError:
        error = DomainError(
            "provider_connection", "无法连接模型服务或流中断，请检查运行时地址及网络", 502
        )
    except DomainError as exc:
        error = exc
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        error = DomainError("provider_protocol", "模型返回格式与运行时协议不兼容", 422)
    error.details = {
        **error.details,
        "diagnostics": {
            **metadata,
            **error.details.get("diagnostics", {}),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        },
        "meaningful_output": assembly.meaningful or bool(error.details.get("partial_response")),
        "partial_response": assembly.content or error.details.get("partial_response", ""),
        "usage": _usage(assembly.usage) or error.details.get("usage", {}),
    }
    if observer:
        await observer(
            {
                "kind": "incomplete",
                "content": error.details["partial_response"],
                "usage": error.details["usage"],
                "elapsed": time.monotonic() - started,
            }
        )
    raise error
