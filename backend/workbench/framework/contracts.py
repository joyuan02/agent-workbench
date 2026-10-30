"""Small contracts for genuinely replaceable boundaries, not a second workflow engine."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel


class ModelAdapter(Protocol):
    async def complete(self, request: dict): ...


class AgentRuntimeAdapter(ModelAdapter, Protocol):
    """An executor must also disclose instructions/Skills, isolation and cancellation support."""


class EnvironmentAdapter(Protocol):
    def observe(self, state: dict, participant: str) -> dict: ...

    def transition(self, state: dict, action: dict) -> dict: ...


class Evaluator(Protocol):
    def evaluate(self, content: str, rules: list[dict]) -> dict: ...


@dataclass(frozen=True)
class CapabilityProvider:
    id: str
    version: str
    name: str
    description: str
    category: str
    arguments: type[BaseModel]
    invoke: Callable[[BaseModel, dict], Awaitable[dict]]
    effect: Literal["pure", "read", "write"] = "pure"
    retry_safe: bool = True
    requires: tuple[str, ...] = ("tools",)
    timeout_seconds: int = 30
    output: type[BaseModel] | None = None
    implementation_id: str | None = None
    resource_kind: str | None = None
    availability: Callable[[dict, str | None], str | None] | None = None
    reconcile: Callable[[BaseModel, dict], Awaitable[dict]] | None = None

    @property
    def tool_name(self):
        return "cap_" + self.id.replace(".", "_")

    def describe(self):
        return {
            "id": self.id,
            "version": self.version,
            "provider_id": self.implementation_id or self.id,
            "provider_version": self.version,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "effect": self.effect,
            "retry_safe": self.retry_safe,
            "requires": list(self.requires),
            "timeout_seconds": self.timeout_seconds,
            "resource_kind": self.resource_kind,
            "reconcilable": self.reconcile is not None,
            "tool": self.definition(),
            "output_schema": self.output.model_json_schema() if self.output else {"type": "object"},
        }

    def definition(self):
        return {
            "name": self.tool_name,
            "description": self.description,
            "parameters": self.arguments.model_json_schema(),
        }
