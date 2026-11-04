"""Execution driver registration. New executors own their local sessions, not task state."""

from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel

from workbench.common import StrictModel
from workbench.framework.registry import Registry


class DriverOptions(StrictModel):
    pass


@dataclass(frozen=True)
class RuntimeDriver:
    id: str
    version: str
    name: str
    kind: str
    factory: Callable
    freeze: Callable
    options: type[BaseModel] = DriverOptions
    controls: dict[str, bool | None] = field(default_factory=dict)

    def describe(self):
        return {
            "id": self.id,
            "version": self.version,
            "name": self.name,
            "kind": self.kind,
            "config_schema": self.options.model_json_schema(),
            "controls": self.controls,
        }


drivers: Registry[RuntimeDriver] = Registry("执行驱动")


def register_driver(driver: RuntimeDriver):
    drivers.register(driver.id, driver.version, driver)


def validate_controls(driver, config):
    if driver["kind"] != "agent_executor":
        return
    from workbench.errors import DomainError

    controls = driver.get("controls", {})
    required = ["instructions", "context_isolation"]
    if config.get("sop"):
        required.append("sop")
    if config.get("skill_version_ids"):
        required.append("skills")
    if config.get("capability_ids"):
        required.append("platform_tools")
    if config.get("work_contract", {}).get("mode", "off") != "off":
        required.append("work_contract")
    missing = [key for key in required if controls.get(key) is not True]
    if missing:
        raise DomainError(
            "executor_configuration_unsupported",
            "执行器尚未确认支持本次配置：" + ", ".join(missing),
        )
