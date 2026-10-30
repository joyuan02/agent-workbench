"""Versioned model transports; vendors are metadata, never task routing conditions."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel

from workbench.common import StrictModel
from workbench.errors import DomainError
from workbench.framework.registry import Registry


class NativeOptions(StrictModel):
    pass


@dataclass(frozen=True)
class ModelTransport:
    id: str
    version: str
    name: str
    protocols: tuple[str, ...]
    invoke: Callable[..., Awaitable]
    options: type[BaseModel] = NativeOptions
    kind: str = "model"

    def describe(self):
        return {
            "id": self.id,
            "version": self.version,
            "name": self.name,
            "kind": self.kind,
            "protocols": list(self.protocols),
            "config_schema": self.options.model_json_schema(),
        }


transports: Registry[ModelTransport] = Registry("模型适配器")


async def native(*args, **kwargs):
    from workbench.channels.transport import native_generate_text

    return await native_generate_text(*args, **kwargs)


transports.register(
    "native-text",
    "2",
    ModelTransport("native-text", "2", "模型 API", ("responses", "chat_completions"), native),
)

transports.register(
    "native-media",
    "3",
    ModelTransport(
        "native-media", "3", "模型 API（图像输入）", ("responses", "chat_completions"), native
    ),
)


def resolve_adapter(config):
    adapter = transports.get(config.adapter_id, config.adapter_version)
    if config.protocol not in adapter.protocols:
        raise DomainError("adapter_protocol", "所选适配器不支持此协议")
    adapter.options.model_validate(config.adapter_options)
    return adapter
