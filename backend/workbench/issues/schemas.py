from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel
from workbench.policies import MAX_CALLS, MAX_MEMBERS


class Participant(StrictModel):
    slot: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    agent_version_id: str
    responsibility: str = Field(default="", max_length=2000)


class IssueConfig(StrictModel):
    goal: str = Field(min_length=1, max_length=10000)
    background: str = Field(default="", max_length=30000)
    constraints: str = Field(default="", max_length=10000)
    acceptance: str = Field(
        default="交付可检查的成果，保留不确定性与未解决问题。", max_length=10000
    )
    participants: list[Participant] = Field(default_factory=list, max_length=MAX_MEMBERS)
    mode: Literal["single", "review", "independent"] = "single"
    rounds: int = Field(default=1, ge=1, le=2)
    max_calls: int = Field(default=12, ge=1, le=MAX_CALLS)
    input_artifact_ids: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def unique_slots(self):
        slots = [p.slot for p in self.participants]
        if len(slots) != len(set(slots)):
            raise ValueError("参与者槽位不能重复")
        if len(self.input_artifact_ids) != len(set(self.input_artifact_ids)):
            raise ValueError("输入成果不能重复")
        return self


class IssueCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    parent_id: str | None = None
    dependency_ids: list[str] = Field(default_factory=list, max_length=30)
    config: IssueConfig


class IssueUpdate(IssueCreate):
    expected_revision: int = Field(ge=1)
