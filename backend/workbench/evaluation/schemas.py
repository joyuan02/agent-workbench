from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel
from workbench.runtime.verification import DeliveryRule


class EvaluationCase(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    input: str = Field(default="", max_length=20000)
    split: Literal["train", "validation", "test"] = "test"
    required_text: list[str] = Field(default_factory=list, max_length=30)
    forbidden_text: list[str] = Field(default_factory=list, max_length=30)
    rules: list[DeliveryRule] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def checks_present(self):
        if not self.required_text and not self.forbidden_text and not self.rules:
            raise ValueError("每个案例至少配置一项检查")
        if any(not s or len(s) > 1000 for s in [*self.required_text, *self.forbidden_text]):
            raise ValueError("检查文本必须是 1–1000 字符")
        return self


class EvaluationCandidate(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    label: str = Field(min_length=1, max_length=100)
    outputs: dict[str, str] = Field(min_length=1, max_length=30)


class EvaluationCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    cases: list[EvaluationCase] = Field(min_length=1, max_length=30)
    candidates: list[EvaluationCandidate] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def paired_outputs(self):
        keys = {c.key for c in self.cases}
        if len(keys) != len(self.cases) or len({c.key for c in self.candidates}) != len(
            self.candidates
        ):
            raise ValueError("案例和候选方案编号分别保持唯一")
        for candidate in self.candidates:
            if set(candidate.outputs) != keys:
                raise ValueError("所有候选方案必须使用完全相同的案例")
            if any(not s.strip() or len(s) > 100000 for s in candidate.outputs.values()):
                raise ValueError("每份输出必须是 1–100000 字符的正文")
        return self
