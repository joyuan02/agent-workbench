"""Deterministic rule transitions. Rejected actions leave state unchanged."""

from copy import deepcopy
from typing import Annotated

from pydantic import Field, model_validator

from workbench.common import StrictModel, fingerprint

BoundedInt = Annotated[int, Field(strict=True, ge=-(10**9), le=10**9)]


class RuleAction(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    changes: dict[str, BoundedInt] = Field(min_length=1, max_length=30)
    requires_at_least: dict[str, BoundedInt] = Field(default_factory=dict, max_length=30)


class EnvironmentSpec(StrictModel):
    name: str = Field(default="规则环境", min_length=1, max_length=100)
    initial: dict[str, BoundedInt] = Field(min_length=1, max_length=30)
    lower_bounds: dict[str, BoundedInt] = Field(default_factory=dict, max_length=30)
    upper_bounds: dict[str, BoundedInt] = Field(default_factory=dict, max_length=30)
    goals_at_least: dict[str, BoundedInt] = Field(min_length=1, max_length=30)
    actions: list[RuleAction] = Field(min_length=1, max_length=30)
    max_steps: int = Field(default=30, ge=1, le=100)

    @model_validator(mode="after")
    def valid_state(self):
        names = set(self.initial)
        if any(not k or len(k) > 80 for k in names):
            raise ValueError("状态名称长度需为 1–80 字符")
        if len({a.name for a in self.actions}) != len(self.actions):
            raise ValueError("动作名称不能重复")
        maps = [self.initial, self.lower_bounds, self.upper_bounds, self.goals_at_least]
        maps += [m for a in self.actions for m in (a.changes, a.requires_at_least)]
        if any(set(m) - names for m in maps):
            raise ValueError("动作与约束必须引用已定义状态")
        if any(type(v) is not int or abs(v) > 10**9 for m in maps for v in m.values()):
            raise ValueError("状态与变化量必须是有界整数")
        if any(
            not self.lower_bounds.get(k, -(10**9)) <= v <= self.upper_bounds.get(k, 10**9)
            for k, v in self.initial.items()
        ):
            raise ValueError("初始状态不满足边界")
        return self


class SimulateArgs(StrictModel):
    environment: EnvironmentSpec
    actions: list[str] = Field(default_factory=list, max_length=100)


class RuleEnvironment:
    version = "finite-resource-rules/1"

    def __init__(self, spec: EnvironmentSpec):
        self.spec = spec

    def observe(self, state: dict, participant: str) -> dict:
        return {"participant": participant, "state": deepcopy(state)}

    def transition(self, state: dict, requested: dict) -> dict:
        spec, name = self.spec, requested.get("name")
        action = next((a for a in spec.actions if a.name == name), None)
        if not action:
            return {"state": deepcopy(state), "status": "unknown_action"}
        if any(state[k] < v for k, v in action.requires_at_least.items()):
            return {"state": deepcopy(state), "status": "precondition_failed"}
        updated = {k: v + action.changes.get(k, 0) for k, v in state.items()}
        if any(
            not spec.lower_bounds.get(k, -(10**9)) <= v <= spec.upper_bounds.get(k, 10**9)
            for k, v in updated.items()
        ):
            return {"state": deepcopy(state), "status": "constraint_violation"}
        return {"state": updated, "status": "accepted"}


async def simulate(args: SimulateArgs, _context):
    spec = args.environment
    environment = RuleEnvironment(spec)
    state = deepcopy(spec.initial)
    trajectory = []
    for name in args.actions[: spec.max_steps]:
        before = deepcopy(state)
        transition = environment.transition(state, {"name": name})
        state, status = transition["state"], transition["status"]
        trajectory.append({"action": name, "before": before, "after": state, "status": status})
        if status != "accepted":
            break
    legal = (
        all(t["status"] == "accepted" for t in trajectory) and len(args.actions) <= spec.max_steps
    )
    return {
        "state": state,
        "trajectory": trajectory,
        "legal": legal,
        "goal_met": legal and all(state[k] >= v for k, v in spec.goals_at_least.items()),
        "environment_version": environment.version,
        "environment_hash": fingerprint(spec.model_dump()),
        "evaluator_version": "minimum-state-goals/1",
        "meaning": "仅验证所给合成规则与动作序列，不预测现实效果。",
    }
