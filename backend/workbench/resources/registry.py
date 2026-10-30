from dataclasses import dataclass

from pydantic import BaseModel

from workbench.framework.registry import Registry
from workbench.resources.schemas import GatewayOptions, TavilyOptions


@dataclass(frozen=True)
class ServiceProvider:
    id: str
    kind: str
    name: str
    options: type[BaseModel]
    version: str = "1"


services = Registry("外部服务实现")
services.register("tavily", "1", ServiceProvider("tavily", "research", "Tavily", TavilyOptions))
services.register(
    "sandbox-gateway",
    "1",
    ServiceProvider("sandbox-gateway", "environment", "隔离执行服务", GatewayOptions),
)
