"""One native payload builder for transport, counting, preflight and audit."""

import json

from workbench.channels.profiles import resolve_profile
from workbench.channels.tool_protocol import attach_tools
from workbench.errors import DomainError
from workbench.policies import MAX_REQUEST_BYTES


def build_payload(
    config, messages, model, temperature, max_output_tokens, tools=None, *, profile=None
):
    profile = profile or resolve_profile(config, model)
    image_parts = [
        part
        for message in messages
        if message.get("role") == "user" and isinstance(message.get("content"), list)
        for part in message["content"]
        if isinstance(part, dict) and part.get("type") in ("input_image", "image_url")
    ]
    if image_parts:
        if (config.adapter_id, config.adapter_version) != ("native-media", "3"):
            raise DomainError("media_adapter_required", "图像输入需要 native-media/3 适配器")
        if profile.get("vision") is not True:
            raise DomainError("model_vision_unknown", "所选模型未明确配置图像输入能力")
        if len(image_parts) > min(profile.get("max_images") or 8, 20):
            raise DomainError("model_image_limit", "图像数量超出模型或平台限制")
    if profile.get("protocol") and profile["protocol"] != config.protocol:
        raise DomainError("model_protocol", "所选模型能力档案与通道协议不一致")
    if tools and profile.get("tools") is False:
        raise DomainError("model_tools_unsupported", "所选模型已配置为不支持本任务需要的工具")
    if config.streaming and profile.get("streaming") is False:
        raise DomainError("model_streaming_unsupported", "所选模型已配置为不支持流式响应")
    if profile.get("max_output_tokens") and max_output_tokens > profile["max_output_tokens"]:
        raise DomainError("model_output_budget", "输出目标超过所选模型配置上限")
    if config.protocol == "responses":
        payload = {
            "model": model,
            "input": messages,
            "max_output_tokens": max_output_tokens,
            "store": False,
        }
    else:
        parameter = profile.get("token_parameter") or config.token_parameter
        if parameter not in ("max_tokens", "max_completion_tokens"):
            raise DomainError("model_parameter", "输出参数名称不受支持")
        payload = {"model": model, "messages": messages, parameter: max_output_tokens}
        if config.vendor == "kimi":
            from workbench.channels.kimi import apply_parameters

            apply_parameters(payload, config, model)
        elif config.vendor == "deepseek" and config.enable_thinking is not None:
            payload["thinking"] = {"type": "enabled" if config.enable_thinking else "disabled"}
        elif config.enable_thinking is not None:
            payload["enable_thinking"] = config.enable_thinking
    if config.reasoning_effort and config.vendor != "kimi":
        if config.reasoning_effort not in profile.get("reasoning_efforts", []):
            raise DomainError(
                "model_reasoning_unsupported", "请在当前模型的能力档案中配置支持的推理强度"
            )
        if config.protocol == "responses":
            payload["reasoning"] = {"effort": config.reasoning_effort}
        else:
            payload["reasoning_effort"] = config.reasoning_effort
    attach_tools(payload, config.protocol, tools or [])
    if not profile.get("parallel_tool_calls"):
        payload.pop("parallel_tool_calls", None)
    if (
        config.send_temperature
        and profile.get("temperature") is not False
        and config.vendor != "kimi"
    ):
        payload["temperature"] = temperature
    if config.streaming:
        payload["stream"] = True
        if config.protocol == "chat_completions" and (
            profile.get("stream_usage") is True or config.stream_usage
        ):
            payload["stream_options"] = {"include_usage": True}
    if len(json.dumps(payload, ensure_ascii=False).encode()) > MAX_REQUEST_BYTES:
        raise DomainError(
            "request_resource_limit", "完整请求超出平台 24 MiB 资源上限，请减少本次引用"
        )
    return payload


def input_payload(payload):
    return {
        k: v
        for k, v in payload.items()
        if k
        in (
            "model",
            "input",
            "tools",
            "instructions",
            "previous_response_id",
            "text",
            "reasoning",
            "truncation",
        )
    }
