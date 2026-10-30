"""Useful deterministic providers; no Python eval, subprocess or implicit network calls."""

from pydantic import Field

from workbench.common import StrictModel
from workbench.framework.contracts import CapabilityProvider
from workbench.runtime.calculation import calculate
from workbench.runtime.verification import DeliveryRule, check_delivery


class CalculateArgs(StrictModel):
    expression: str = Field(min_length=1, max_length=500)


class ValidateArgs(StrictModel):
    content: str = Field(min_length=1, max_length=100000)
    rules: list[DeliveryRule] = Field(min_length=1, max_length=20)


async def arithmetic(args: CalculateArgs, _context):
    return calculate(args.expression)


async def validation(args: ValidateArgs, _context):
    return check_delivery(args.content, [r.model_dump() for r in args.rules])


def install():
    from workbench.guidance.providers import install as install_guidance

    install_guidance()
    from workbench.planning.service import install as install_planning

    install_planning()
    from workbench.resources.invocations import install as install_resources

    install_resources()
    from workbench.resources.gateway import install as install_workspace

    install_workspace()
    from workbench.simulation.sessions import install as install_scenarios

    install_scenarios()
    from workbench.capabilities.registry import register
    from workbench.simulation.environment import SimulateArgs, simulate

    for provider in (
        CapabilityProvider(
            "calculate",
            "1",
            "计算",
            "验证有界数值表达式，支持加减乘除与括号，不执行代码。",
            "计算",
            CalculateArgs,
            arithmetic,
        ),
        CapabilityProvider(
            "validate_delivery",
            "1",
            "交付检查",
            "按指定 JSON 结构与数值规则检查内容；不判断现实事实。",
            "评估",
            ValidateArgs,
            validation,
        ),
        CapabilityProvider(
            "simulate",
            "1",
            "规则推演",
            "在用户定义的有限规则环境中执行动作序列，返回状态、轨迹及目标检查。结果仅适用于给定规则。",
            "推演",
            SimulateArgs,
            simulate,
        ),
    ):
        register(provider)
