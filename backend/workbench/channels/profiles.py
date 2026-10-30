"""Capabilities belong to a model deployment; unknown is never advertised as tested."""

from copy import deepcopy
from urllib.parse import urlsplit

from pydantic import Field

from workbench.common import StrictModel, fingerprint
from workbench.policies import MAX_GENERATION_TOKENS, SNAPSHOT_VERSION


class ModelProfile(StrictModel):
    model: str = Field(min_length=1, max_length=150)
    context_tokens: int | None = Field(default=None, ge=2048, le=10_000_000)
    max_output_tokens: int | None = Field(default=None, ge=100, le=MAX_GENERATION_TOKENS)
    protocol: str | None = None
    token_parameter: str | None = None
    streaming: bool | None = None
    tools: bool | None = None
    vision: bool | None = None
    max_images: int | None = Field(default=None, ge=1, le=100)
    max_image_bytes: int | None = Field(default=None, ge=1024, le=20 * 1024 * 1024)
    stream_usage: bool | None = None
    structured_output: bool | None = None
    parallel_tool_calls: bool | None = None
    temperature: bool | None = None
    reasoning_efforts: list[str] = Field(default_factory=list, max_length=10)
    thinking_parameter: str | None = None
    token_counting: str = "estimate"
    source: str = "manual"
    source_url: str | None = None
    updated_at: str | None = None


def resolve_profile(config, model):
    raw = config.model_dump() if hasattr(config, "model_dump") else config
    # Only the documented official deployment gets a built-in capability record.
    host = urlsplit(raw.get("base_url", "")).hostname
    official_k3 = (
        host in ("api.moonshot.cn", "api.moonshot.ai", "api.kimi.com", "api.kimi.ai")
        and model == "kimi-k3"
    )
    profile = {
        "model": model,
        "context_tokens": None,
        "max_output_tokens": None,
        "protocol": raw.get("protocol", "chat_completions"),
        "token_parameter": raw.get("token_parameter", "max_tokens"),
        "streaming": None,
        "tools": None,
        "vision": None,
        "max_images": None,
        "max_image_bytes": None,
        "stream_usage": None,
        "structured_output": None,
        "temperature": None,
        "reasoning_efforts": [],
        "thinking_parameter": None,
        "token_counting": "estimate",
        "source": "unknown",
        "updated_at": None,
    }
    if official_k3:
        profile.update(
            context_tokens=1048576,
            max_output_tokens=1048576,
            token_parameter="max_completion_tokens",
            streaming=True,
            tools=True,
            stream_usage=True,
            temperature=False,
            reasoning_efforts=["low", "high", "max"],
            source="official-documentation",
            updated_at="2026-10-22",
            source_url="https://platform.kimi.com/docs/api/chat",
        )
    if host == "api.deepseek.com" and model in ("deepseek-flash", "deepseek-v4-pro"):
        profile.update(
            streaming=True,
            tools=True,
            temperature=False,
            thinking_parameter="thinking.type",
            reasoning_efforts=["low", "high", "max"],
            source="official-documentation",
            updated_at="2026-10-24",
            source_url="https://api-docs.deepseek.com/guides/thinking_mode",
        )
    if raw.get("context_window_tokens") is not None:
        profile.update(context_tokens=raw["context_window_tokens"], source="channel-configured")
    if raw.get("max_output_tokens") is not None:
        profile.update(max_output_tokens=raw["max_output_tokens"], source="channel-configured")
    for candidate in raw.get("model_profiles", []):
        if candidate["model"] == model:
            profile.update({k: deepcopy(v) for k, v in candidate.items() if v is not None})
            break
    # Old channel switches are explicit operator configuration, not proof of support.
    profile["configured"] = {
        "streaming": raw.get("streaming", True),
        "temperature": raw.get("send_temperature", True),
    }
    profile["adapter_version"] = (
        f"{raw.get('adapter_id', 'native-text')}/{raw.get('adapter_version', '2')}"
    )
    profile["snapshot_version"] = SNAPSHOT_VERSION
    profile["profile_hash"] = fingerprint(profile)
    return profile


def freeze_effective(config, model, target):
    from workbench.errors import DomainError

    profile = resolve_profile(config, model)
    maximum = profile.get("max_output_tokens")
    if maximum is not None and target > maximum:
        raise DomainError(
            "model_output_budget",
            f"本次输出目标 {target} 超过模型配置上限 {maximum}，请先调整智能体设置",
            details={"profile": profile},
        )
    return {
        "profile": profile,
        "requested_output_tokens": target,
        "effective_output_tokens": target,
        "adapter_version": profile["adapter_version"],
        "snapshot_version": SNAPSHOT_VERSION,
    }
