from typing import Literal

from pydantic import Field

from workbench.common import StrictModel


class WorkflowStart(StrictModel):
    issue_ids: list[str] = Field(min_length=1, max_length=30)
    max_calls: int = Field(default=60, ge=1, le=300)
    preview_hash: str | None = Field(default=None, max_length=64)


class RunAction(StrictModel):
    action: Literal["pause", "resume", "cancel", "retry"]
