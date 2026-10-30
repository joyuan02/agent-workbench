"""Typed tool registry. Tools cannot select their caller or access owner APIs."""

from typing import Literal

from pydantic import Field, model_validator

from workbench.catalog.schemas import ModelSpec
from workbench.common import StrictModel


class EmptyArgs(StrictModel):
    pass


class AgentId(StrictModel):
    agent_id: str = Field(min_length=1, max_length=36)


class SkillId(StrictModel):
    skill_id: str = Field(min_length=1, max_length=36)


class SkillFileArgs(SkillId):
    path: str = Field(min_length=1, max_length=500)
    offset: int = Field(default=0, ge=0, le=4000000)
    length: int = Field(default=20000, ge=1, le=40000)


class AgentChange(StrictModel):
    kind: Literal["create", "update"]
    agent_id: str | None = Field(default=None, min_length=1, max_length=36)
    expected_revision: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    instructions: str | None = Field(default=None, min_length=1, max_length=20000)
    sop: list[str] | None = Field(default=None, max_length=20)
    skill_version_ids: list[str] | None = Field(default=None, max_length=12)
    model: ModelSpec | None = None

    @model_validator(mode="after")
    def complete_change(self):
        if self.kind == "create":
            if self.agent_id is not None or self.expected_revision is not None:
                raise ValueError("创建角色不能指定 ID 或旧版本")
            if not self.name or not self.instructions:
                raise ValueError("创建角色需要名称和完整指令")
        elif not self.agent_id or self.expected_revision is None:
            raise ValueError("修改角色需要 ID 和当前版本号")
        if not any(
            getattr(self, key) is not None
            for key in ("name", "description", "instructions", "sop", "skill_version_ids", "model")
        ):
            raise ValueError("没有需要修改的字段")
        return self


class ChangeBatch(StrictModel):
    reason: str = Field(min_length=1, max_length=2000)
    changes: list[AgentChange] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_targets(self):
        targets = [change.agent_id for change in self.changes if change.kind == "update"]
        if len(targets) != len(set(targets)):
            raise ValueError("同一批次不能重复修改同一个角色")
        return self


REGISTRY = {
    "workbench_list_agents": (
        EmptyArgs,
        "agents.read",
        "列出授权范围内的智能体名称、ID、版本和用途。不会读取任何聊天历史。",
    ),
    "workbench_get_agent": (
        AgentId,
        "agents.read",
        "读取指定智能体的最新配置，用于了解指令、SOP 和 Skill 绑定。",
    ),
    "workbench_list_skills": (
        EmptyArgs,
        "skills.read",
        "列出可读取的已有 Skills 的 ID、名称、用途和包内文件数。",
    ),
    "workbench_get_skill": (
        SkillId,
        "skills.read",
        "读取已有 Skill 的正文片段、元数据及包内文件列表。",
    ),
    "workbench_read_skill_file": (
        SkillFileArgs,
        "skills.read",
        "按相对路径读取授权 Skill 包内的 UTF-8 文本；可分段读取。不会执行脚本。",
    ),
    "workbench_list_runtimes": (
        EmptyArgs,
        "agents.model",
        "列出允许分配给角色的已有模型通道，不提供密钥或编辑通道。",
    ),
    "workbench_change_agents": (
        ChangeBatch,
        None,
        "原子创建或完善智能体。只提供要修改的字段；更新需使用最新版本号。Skill 与模型有独立授权。创建时不指定模型则使用演示模型，不启动任何任务。需确认时返回待确认，不能声称已执行。发布后关联工作区与私聊的后续任务自动跟随新版本。",
    ),
}


def tool_definitions(config: dict) -> list[dict]:
    definitions = []
    rules = config.get("rules", {})
    for name, (schema, action, description) in REGISTRY.items():
        if action:
            enabled = rules.get(action, {}).get("mode", "deny") != "deny"
        else:
            enabled = any(
                rules.get(a, {}).get("mode", "deny") != "deny"
                for a in ("agents.create", "agents.update", "agents.bind_skills", "agents.model")
            )
        if enabled:
            definitions.append(
                {"name": name, "description": description, "parameters": schema.model_json_schema()}
            )
    return definitions
