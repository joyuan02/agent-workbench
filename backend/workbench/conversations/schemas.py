from typing import Literal

from pydantic import Field, model_validator

from workbench.attachments.schemas import AttachmentRef
from workbench.common import StrictModel
from workbench.framework.context_policy import ContextPolicy
from workbench.framework.graph import TaskStep
from workbench.framework.resolution import ExecutionOptions
from workbench.policies import MAX_MEMBERS
from workbench.resources.schemas import EnvironmentPolicy, ResearchPolicy, ScenarioPolicy
from workbench.runtime.execution_policy import ExecutionPolicy


class Mention(StrictModel):
    agent_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=2, max_length=102)


class RunSettings(ExecutionPolicy):
    scenario: ScenarioPolicy = Field(default_factory=ScenarioPolicy)
    research: ResearchPolicy = Field(default_factory=ResearchPolicy)
    environment: EnvironmentPolicy = Field(default_factory=EnvironmentPolicy)
    max_active_steps: int = Field(default=3, ge=1, le=12)
    steps: list[TaskStep] = Field(default_factory=list, max_length=12)
    execution: ExecutionOptions = Field(default_factory=ExecutionOptions)
    total_timeout_seconds: int = Field(default=3600, ge=30, le=86400)
    context_mode: Literal["discussion", "independent"] = "independent"
    context_policy: ContextPolicy = Field(default_factory=ContextPolicy)
    allow_delegation: bool = False
    delegate_agent_ids: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)


class StageUpdate(StrictModel):
    stage: Literal["prepare", "running", "review", "completed"]
    expected_revision: int = Field(ge=1)


class MemberCreate(StrictModel):
    agent_version_id: str
    alias: str = Field(default="", max_length=100, pattern=r"^[^@\n\r]*$")
    instructions: str = Field(default="", max_length=10000)
    channel_id: str | None = None
    instruction_mentions: list[Mention] = Field(default_factory=list, max_length=30)


class MemberUpdate(MemberCreate):
    active: bool = True
    expected_revision: int = Field(ge=1)


class ConversationCreate(StrictModel):
    project_id: str | None = None
    use_project_background: bool = False
    kind: Literal["workspace", "private"] = "workspace"
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    owner_agent_id: str | None = None
    description_mentions: list[Mention] = Field(default_factory=list, max_length=60)
    run_settings: RunSettings = Field(default_factory=RunSettings)
    parent_issue_id: str | None = None
    members: list[MemberCreate] = Field(default_factory=list, max_length=MAX_MEMBERS)

    @model_validator(mode="after")
    def private_member(self):
        if self.kind == "private" and (len(self.members) != 1 or self.parent_issue_id):
            raise ValueError("私聊需且只能选择一个智能体，不设置父 Issue")
        return self


class ConversationUpdate(StrictModel):
    project_id: str | None = None
    use_project_background: bool | None = None
    owner_agent_id: str | None = None
    description_mentions: list[Mention] = Field(default_factory=list, max_length=60)
    run_settings: RunSettings = Field(default_factory=RunSettings)
    expected_revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    parent_issue_id: str | None = None
    archived: bool = False


class TaskRequest(ExecutionPolicy):
    scenario: ScenarioPolicy | None = None
    research: ResearchPolicy | None = None
    environment: EnvironmentPolicy | None = None
    case_ids: list[str] = Field(default_factory=list, max_length=8)
    steps: list[TaskStep] = Field(default_factory=list, max_length=12)
    execution: ExecutionOptions = Field(default_factory=ExecutionOptions)
    step_overrides: dict[str, ExecutionOptions] = Field(default_factory=dict, max_length=12)
    intent: Literal["auto", "independent", "new_round"] = "auto"
    content: str = Field(min_length=1, max_length=20000)
    execute: bool = True
    mentions: list[Mention] = Field(default_factory=list, max_length=60)
    recipient_ids: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)
    context_mode: Literal["discussion", "independent"] = "discussion"
    context_policy: ContextPolicy | None = None
    inherit_wait_outputs: bool | None = None
    message_ids: list[str] = Field(default_factory=list, max_length=20)
    artifact_ids: list[str] = Field(default_factory=list, max_length=20)
    material_ids: list[str] = Field(default_factory=list, max_length=20)
    attachment_refs: list[AttachmentRef] = Field(default_factory=list, max_length=20)
    wait_for: list[str] = Field(default_factory=list, max_length=20)


class MaterialCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=200000)


class ExecutionAction(StrictModel):
    action: Literal["pause", "resume", "cancel", "retry", "rerun", "continue", "research_recheck"]
    step_key: str | None = Field(default=None, max_length=100)


class TaskDelete(StrictModel):
    expected_revision: int = Field(ge=1)
    include_children: bool = False
    scope_hash: str = Field(min_length=64, max_length=64)


class TaskRestore(StrictModel):
    expected_revision: int = Field(ge=1)
