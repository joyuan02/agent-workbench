from typing import Literal

from pydantic import Field, field_validator

from workbench.common import StrictModel


class PublishDraft(StrictModel):
    attempt_id: str
    expected_artifact_id: str | None = None


class ReviewNoteCreate(StrictModel):
    source_message_id: str
    source_hash: str = Field(min_length=64, max_length=64)
    target_agent_id: str
    target_step_id: str | None = None
    body: str = Field(min_length=1, max_length=8000)

    @field_validator("body")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("转交内容不能为空")
        return value


class AnnotationCreate(StrictModel):
    kind: Literal["given_fact", "calculation", "inference", "assumption", "revision"]
    text: str = Field(min_length=1, max_length=4000)
    basis: str = Field(default="", max_length=4000)
    expression: str = Field(default="", max_length=200)


class ArtifactReview(StrictModel):
    expected_hash: str = Field(min_length=64, max_length=64)
    accepted: bool
    note: str = Field(default="", max_length=4000)
