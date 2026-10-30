from typing import Literal

from pydantic import Field

from workbench.common import StrictModel
from workbench.policies import MAX_MEMORY_ENTRIES


class MemoryEntry(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=8000)
    kind: Literal["user_given", "calculation", "agent_opinion", "assumption", "decision"]
    status: Literal["valid", "unverified", "disputed", "rejected", "superseded"] = "unverified"
    scope: Literal["task", "branch"] = "task"
    branch_id: str | None = Field(default=None, max_length=36)
    sources: list[str] = Field(default_factory=list, max_length=20)
    supersedes: str | None = Field(default=None, max_length=80)
    basis: str = Field(default="", max_length=4000)
    valid_until: float | None = Field(default=None, ge=0)
    applicability: str = Field(default="", max_length=2000)


class MemoryEdit(StrictModel):
    expected_revision: int = Field(ge=0)
    expected_epoch: int = Field(ge=1)
    entries: list[MemoryEntry] = Field(max_length=MAX_MEMORY_ENTRIES)


class MemoryCommand(StrictModel):
    expected_revision: int = Field(ge=0)
    expected_epoch: int = Field(ge=1)


class MemoryPatch(MemoryCommand):
    upserts: list[MemoryEntry] = Field(default_factory=list, max_length=MAX_MEMORY_ENTRIES)
    delete_ids: list[str] = Field(default_factory=list, max_length=MAX_MEMORY_ENTRIES)


class MemoryAdopt(MemoryCommand):
    message_id: str
    text: str | None = Field(default=None, min_length=1, max_length=8000)
    kind: Literal["user_given", "agent_opinion", "assumption", "decision"] = "agent_opinion"
    status: Literal["unverified", "disputed", "valid"] = "unverified"
    scope: Literal["task", "branch"] = "task"
    supersedes: str | None = None
