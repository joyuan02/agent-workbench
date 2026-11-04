from typing import Self

from pydantic import Field, field_validator, model_validator

from workbench.assurance.schemas import LearnedRule, WorkContract
from workbench.common import StrictModel
from workbench.policies import MAX_GENERATION_TOKENS, MAX_SELECTED_CAPABILITIES
from workbench.runtime.verification import DeliveryRule


class ModelSpec(StrictModel):
    provider: str = Field(default="demo", pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    driver_version: str | None = Field(default=None, min_length=1, max_length=30)
    driver_options: dict = Field(default_factory=dict)
    channel_id: str | None = Field(default=None, min_length=1, max_length=36)
    model: str = Field(default="", max_length=150)
    temperature: float = Field(default=0.3, ge=0, le=2)
    max_output_tokens: int = Field(default=2000, ge=100, le=MAX_GENERATION_TOKENS)

    @model_validator(mode="after")
    def channel_binding(self) -> Self:
        if self.provider == "channel" and not self.channel_id:
            raise ValueError("请选择连接通道")
        if self.provider != "channel" and self.channel_id is not None:
            raise ValueError("当前模型模式不能绑定连接通道")
        return self


class AgentConfig(StrictModel):
    learned_rules: list[LearnedRule] = Field(default_factory=list, max_length=20)
    work_contract: WorkContract = Field(default_factory=WorkContract)
    capability_ids: list[str] = Field(default_factory=list, max_length=MAX_SELECTED_CAPABILITIES)
    delivery_checks: list[DeliveryRule] = Field(default_factory=list, max_length=20)
    instructions: str = Field(min_length=1, max_length=20000)
    sop: list[str] = Field(default_factory=list, max_length=20)
    output_requirements: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("output_requirements")
    @classmethod
    def clean_requirements(cls, values):
        if any(not value.strip() or len(value) > 100 for value in values):
            raise ValueError("每项交付关键词需为 1–100 字符")
        return list(dict.fromkeys(value.strip() for value in values))

    skill_version_ids: list[str] = Field(default_factory=list, max_length=12)
    model: ModelSpec = Field(default_factory=ModelSpec)


class AgentCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)
    config: AgentConfig


class AgentPublish(AgentCreate):
    expected_revision: int = Field(ge=1)


class SkillCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)
    content: str = Field(min_length=1, max_length=100000)


class CatalogDelete(StrictModel):
    expected_revision: int = Field(ge=1)
    impact_hash: str = Field(min_length=64, max_length=64)
    detach: bool = False


class SkillRename(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    expected_revision: int = Field(ge=1)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError("名称不能为空或包含控制字符")
        return value
