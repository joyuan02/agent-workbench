from ipaddress import ip_address
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator

from workbench.channels.profiles import ModelProfile
from workbench.common import StrictModel
from workbench.policies import MAX_GENERATION_TOKENS


def is_loopback_endpoint(value: str) -> bool:
    host = urlsplit(value).hostname
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


class ConnectionConfig(StrictModel):
    vendor: str = Field(default="compatible", pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    adapter_id: str = Field(default="native-text", min_length=1, max_length=100)
    adapter_version: str = Field(default="2", min_length=1, max_length=30)
    adapter_options: dict = Field(default_factory=dict)
    protocol: str = Field(default="chat_completions", min_length=1, max_length=100)
    base_url: str = Field(min_length=1, max_length=500)
    default_model: str = Field(min_length=1, max_length=150)
    timeout_seconds: int = Field(default=90, ge=1, le=600)
    streaming: bool = True
    connect_timeout_seconds: int = Field(default=20, ge=1, le=120)
    first_response_timeout_seconds: int = Field(default=180, ge=1, le=900)
    idle_timeout_seconds: int = Field(default=90, ge=1, le=600)
    total_timeout_seconds: int = Field(default=900, ge=1, le=3600)
    context_window_tokens: int | None = Field(default=None, ge=2048, le=10_000_000)
    max_output_tokens: int | None = Field(default=None, ge=100, le=MAX_GENERATION_TOKENS)
    model_profiles: list[ModelProfile] = Field(default_factory=list, max_length=100)
    account_group: str | None = Field(default=None, max_length=100)
    max_concurrent_calls: int = Field(default=2, ge=1, le=32)
    requests_per_minute: int | None = Field(default=None, ge=1, le=10000)
    stream_usage: bool = False
    count_input_tokens: bool = False
    requires_api_key: bool = True
    send_temperature: bool = True
    token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    enable_thinking: bool | None = None
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"] | None = (
        None
    )

    @field_validator("default_model")
    @classmethod
    def model_name(cls, value: str) -> str:
        if not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("模型名称不能为空或包含控制字符")
        return value.strip()

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        try:
            parsed = urlsplit(value)
            host = parsed.hostname
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("API 地址格式无效") from exc
        if (
            not host
            or parsed.scheme not in ("https", "http")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or "\\" in value
            or any(ord(c) < 33 for c in value)
        ):
            raise ValueError("API 地址需为完整 HTTP(S) 地址，不能包含凭据、查询参数或片段")
        try:
            loopback = ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if parsed.scheme == "http" and not loopback:
            raise ValueError("远程服务需使用 HTTPS；本机服务可使用 HTTP")
        if parsed.path.endswith(("/chat/completions", "/responses")):
            raise ValueError("填写基础地址即可，不要包含 /chat/completions 或 /responses")
        return value

    @model_validator(mode="after")
    def thinking_protocol(self) -> Self:
        from workbench.channels.adapters import resolve_adapter

        resolve_adapter(self)
        if self.enable_thinking is not None and self.protocol != "chat_completions":
            raise ValueError("enable_thinking 仅适用于 Chat Completions 通道")
        if self.vendor == "kimi" and self.protocol != "chat_completions":
            raise ValueError("Kimi 通道使用 Chat Completions 协议")
        if len({p.model for p in self.model_profiles}) != len(self.model_profiles):
            raise ValueError("同一模型只能配置一份能力档案")
        return self


class ChannelCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    config: ConnectionConfig
    api_key: SecretStr | None = None
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def channel_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("通道名称不能为空")
        return value.strip()

    @field_validator("api_key")
    @classmethod
    def credential(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            raw = value.get_secret_value()
            if not 1 <= len(raw) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in raw):
                raise ValueError("API Key 必须是 1–4096 个不含空白的 ASCII 字符")
        return value


class ChannelPublish(ChannelCreate):
    expected_revision: int = Field(ge=1)


class ChannelTest(StrictModel):
    expected_revision: int = Field(ge=1)
    feature: Literal["text", "streaming", "tools"] = "text"
    max_output_tokens: int | None = Field(default=None, ge=128, le=8192)
