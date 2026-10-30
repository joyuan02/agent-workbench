from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel
from workbench.experiments.schemas import ExperimentCreate
from workbench.simulation.environment import EnvironmentSpec
from workbench.simulation.sessions import Position, Strategy


class Binding(StrictModel):
    agent_id: str = Field(min_length=1, max_length=36)
    position: str = Field(min_length=1, max_length=80)


class AgentPlan(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    name: str = Field(min_length=1, max_length=100)
    bindings: list[Binding] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def unique_agents(self):
        if len({b.agent_id for b in self.bindings}) != len(self.bindings):
            raise ValueError("同一方案中的智能体不能重复分配位置")
        return self


class CenterCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    project_id: str | None = None
    template_id: str = Field(default="project", max_length=60)
    template_revision: int | None = Field(default=None, ge=1)
    mode: Literal["rules", "negotiation", "agent"] = "rules"
    cases: list[EnvironmentSpec] = Field(default_factory=list, max_length=20)
    strategies: list[Strategy] = Field(default_factory=list, max_length=8)
    positions: dict[str, Position] | None = None
    agent_plans: list[AgentPlan] = Field(default_factory=list, max_length=4)
    instruction: str = Field(
        default="观察场景，依据可见规则选择动作，完成目标并核对最终状态。",
        min_length=1,
        max_length=5000,
    )
    repetitions: int = Field(default=1, ge=1, le=10)
    include_baseline: bool = True
    negotiation: ExperimentCreate | None = None
    linked_conversation_id: str | None = None


class TemplateCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["rules", "negotiation"] = "rules"
    project_id: str | None = None
    definition: dict


class TemplateUpdate(TemplateCreate):
    expected_revision: int = Field(ge=1)


class LinkRequest(StrictModel):
    conversation_id: str


class AdoptRequest(LinkRequest):
    expected_hash: str = Field(min_length=64, max_length=64)
