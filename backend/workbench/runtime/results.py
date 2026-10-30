"""Shared value type; adapters can import it without initializing driver registries."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelResult:
    content: str
    usage: dict
    provider: str
    tool_calls: tuple = ()
    continuation: tuple = ()
    protocol: str = "chat_completions"
    diagnostics: dict = field(default_factory=dict)
