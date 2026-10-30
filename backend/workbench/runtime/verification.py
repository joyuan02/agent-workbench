"""Optional deterministic checks, distinct from semantic or human acceptance."""

import json
import math
from typing import Literal

from pydantic import Field

from workbench.common import StrictModel
from workbench.errors import DomainError


class DeliveryRule(StrictModel):
    kind: Literal["json_object", "required_keys", "number_equals"]
    keys: list[str] = Field(default_factory=list, max_length=30)
    path: list[str] = Field(default_factory=list, max_length=10)
    expected: float | None = None
    tolerance: float = Field(default=0, ge=0, le=1e12)


def check_delivery(content, rules):
    if not rules:
        return {"status": "not_configured", "checks": []}
    body = content.strip()
    if body.startswith("~~~") or body.startswith(chr(96) * 3):
        lines = body.splitlines()
        body = "\n".join(lines[1:-1])
    try:
        value = json.loads(body)
    except ValueError as exc:
        raise DomainError("delivery_validation", "交付要求为可解析的 JSON，当前正文未通过") from exc
    results = []
    for raw in rules:
        rule = DeliveryRule.model_validate(raw)
        valid = isinstance(value, dict)
        if rule.kind == "required_keys":
            valid = valid and all(k in value for k in rule.keys)
        elif rule.kind == "number_equals":
            number = value
            try:
                for part in rule.path:
                    number = number[part]
                valid = (
                    type(number) in (int, float)
                    and rule.expected is not None
                    and math.isfinite(number)
                    and math.isfinite(rule.expected)
                    and abs(number - rule.expected) <= rule.tolerance
                )
            except (KeyError, TypeError):
                valid = False
        results.append({"kind": rule.kind, "passed": valid, "rule": raw})
        if not valid:
            raise DomainError(
                "delivery_validation",
                "交付未通过用户配置的结构或数值检查",
                details={"validation": results},
            )
    return {
        "status": "checks_passed",
        "checks": results,
        "meaning": "仅校验明确规则，未验证现实事实",
    }
