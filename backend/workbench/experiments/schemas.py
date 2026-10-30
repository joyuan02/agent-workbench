from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel


class ScenarioSpec(StrictModel):
    buyer_min: int = Field(default=80, ge=1, le=1000000)
    buyer_max: int = Field(default=140, ge=1, le=1000000)
    seller_min: int = Field(default=65, ge=1, le=1000000)
    seller_max: int = Field(default=125, ge=1, le=1000000)
    max_rounds: int = Field(default=8, ge=1, le=30)
    seed: int = Field(default=42, ge=0, le=2147483647)

    @model_validator(mode="after")
    def valid_ranges(self):
        if self.buyer_min > self.buyer_max or self.seller_min > self.seller_max:
            raise ValueError("参数下限不能大于上限")
        return self


class PolicySpec(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["fixed", "concession"] = "concession"
    initial_fraction: float = Field(default=0.55, ge=0.05, le=1)
    concession_step: float = Field(default=0.07, ge=0, le=0.5)
    accept_counter: bool = True


class ExperimentCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    scenario: ScenarioSpec = Field(default_factory=ScenarioSpec)
    policies: list[PolicySpec] = Field(min_length=2, max_length=4)
    cases: int = Field(default=30, ge=1, le=100)

    @model_validator(mode="after")
    def unique_policies(self):
        keys = [policy.key for policy in self.policies]
        if len(keys) != len(set(keys)):
            raise ValueError("策略 key 不能重复")
        return self
