from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel

ACTIONS = {
    "agents.read": "查看角色配置",
    "agents.create": "创建智能体",
    "agents.update": "修改指令与 SOP",
    "agents.bind_skills": "绑定与解绑 Skills",
    "agents.model": "设置模型与运行时",
    "agents.publish": "发布已有角色的新版本",
    "skills.read": "读取 Skills 与包内文本",
}
READ_ACTIONS = {"agents.read", "skills.read"}


class Rule(StrictModel):
    mode: Literal["deny", "ask", "allow"] = "deny"
    scope: Literal["selected", "created", "all"] = "selected"
    agent_ids: list[str] = Field(default_factory=list, max_length=200)
    allow_protected: bool = False


class PolicyConfig(StrictModel):
    rules: dict[str, Rule] = Field(default_factory=dict)
    skill_scope: Literal["selected", "all"] = "selected"
    skill_ids: list[str] = Field(default_factory=list, max_length=200)
    channel_ids: list[str] = Field(default_factory=list, max_length=100)
    conversation_ids: list[str] = Field(default_factory=list, max_length=100)
    execution_id: str | None = None
    expires_at: float | None = Field(default=None, gt=0)
    max_changes_per_task: int = Field(default=5, ge=1, le=30)
    max_tool_calls_per_task: int = Field(default=30, ge=1, le=100)
    protected: bool = False

    @model_validator(mode="after")
    def known_rules(self):
        if set(self.rules) - ACTIONS.keys():
            raise ValueError("存在未知权限")
        if any(self.rules.get(a, Rule()).mode == "ask" for a in READ_ACTIONS):
            raise ValueError("读取权限请选择直接允许或禁止")
        return self


class PolicyUpdate(StrictModel):
    expected_revision: int = Field(ge=0)
    config: PolicyConfig


class Decision(StrictModel):
    decision: Literal["approve", "reject"]
    expected_digest: str = Field(min_length=64, max_length=64)
