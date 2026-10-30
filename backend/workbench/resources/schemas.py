from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator

from workbench.common import StrictModel


class TavilyOptions(StrictModel):
    timeout_seconds: int = Field(
        default=30,
        ge=5,
        le=120,
        title="请求超时（秒）",
        description="等待 Tavily 搜索或正文提取的最长时间，通常保留默认 30 秒。超时不保证远端未处理请求。",
    )


class GatewayOptions(StrictModel):
    base_url: str = Field(
        max_length=500,
        title="执行服务地址",
        description="填写独立工程执行服务的基础地址，例如 http://127.0.0.1:8091。服务令牌由该执行服务提供；这里不填写模型 API 地址。",
    )
    timeout_seconds: int = Field(
        default=300,
        ge=5,
        le=3600,
        title="请求超时（秒）",
        description="等待执行服务回执的最长时间。命令自身仍有独立执行时限；中断后需核对远端回执。",
    )

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value):
        url = urlsplit(value)
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if (
            (url.scheme != "https" and not (url.scheme == "http" and local))
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("服务地址需为 HTTPS，或本机 HTTP；不含凭据、查询和片段")
        return value.rstrip("/")


class ConnectionCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    provider: str = Field(max_length=100)
    provider_version: str | None = Field(default=None, max_length=30)
    config: dict = Field(default_factory=dict)
    api_key: SecretStr | None = None
    enabled: bool = True


class ConnectionUpdate(ConnectionCreate):
    expected_revision: int = Field(ge=1)


class AgentSetup(StrictModel):
    api_key: SecretStr | None = None
    model: str = Field(default="", max_length=150, pattern=r"^[a-zA-Z0-9_./:-]*$")
    expected_revision: str = Field(min_length=1, max_length=64)


class ResearchPolicy(StrictModel):
    mode: Literal["off", "urls", "search"] = "off"
    connection_id: str | None = None
    budget_mode: Literal["auto", "custom"] = "auto"
    allowed_domains: list[str] = Field(default_factory=list, max_length=30)
    excluded_domains: list[str] = Field(default_factory=list, max_length=30)
    allowed_urls: list[str] = Field(default_factory=list, max_length=30)
    max_searches: int = Field(default=8, ge=0, le=30)
    max_reads: int = Field(default=12, ge=0, le=40)
    max_searches_per_step: int = Field(default=3, ge=0, le=30)
    max_reads_per_step: int = Field(default=5, ge=0, le=40)
    require_evidence: bool = False
    historical: bool = False
    allow_task_egress: bool = False
    require_verified_final_url: bool = False

    @model_validator(mode="before")
    @classmethod
    def preserve_nondefault_legacy_limits(cls, value):
        if isinstance(value, dict) and "budget_mode" not in value:
            defaults = {
                "max_searches": 8,
                "max_reads": 12,
                "max_searches_per_step": 3,
                "max_reads_per_step": 5,
            }
            if any(k in value and value[k] != default for k, default in defaults.items()):
                return {**value, "budget_mode": "custom"}
        return value


class EnvironmentPolicy(StrictModel):
    command_profile: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")
    connection_id: str | None = None
    max_commands: int = Field(default=10, ge=0, le=50)
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    agent_profile: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")


class ScenarioPolicy(StrictModel):
    session_id: str | None = None
    bindings: dict[str, str] = Field(default_factory=dict, max_length=30)


CATEGORIES = Literal["summary", "events", "technical", "content", "inputs", "configuration"]
REPAIR_ACTIONS = Literal["pause", "resume", "retry"]


class CaseCreate(StrictModel):
    source_conversation_id: str
    agent_id: str
    target_conversation_id: str
    target_run_id: str | None = None
    categories: list[CATEGORIES] = Field(
        default_factory=lambda: ["summary", "events", "technical"], min_length=1, max_length=6
    )
    actions: list[REPAIR_ACTIONS] = Field(default_factory=list, max_length=3)
    step_ids: list[str] = Field(default_factory=list, max_length=12)
    max_reads: int = Field(default=30, ge=1, le=100)
    expires_in_seconds: int = Field(default=3600, ge=60, le=86400)
    allow_egress: bool = False


class InspectArgs(StrictModel):
    case_id: str
    section: CATEGORIES = "summary"
    step_id: str | None = None
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=50)


class RepairArgs(StrictModel):
    case_id: str
    action: REPAIR_ACTIONS
    step_key: str | None = None
    reason: str = Field(min_length=1, max_length=4000)


class RepairDecision(StrictModel):
    expected_revision: int = Field(ge=1)
    decision: Literal["approve", "reject"]


class SearchArgs(StrictModel):
    query: str = Field(min_length=1, max_length=2000)
    max_results: int = Field(default=5, ge=1, le=10)
    date_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    date_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class ReadWebArgs(StrictModel):
    source_id: str | None = None
    url: str | None = Field(default=None, max_length=2000)
    refresh: bool = False
