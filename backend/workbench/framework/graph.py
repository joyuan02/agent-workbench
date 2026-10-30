"""Control dependencies and visible input dependencies are separate contracts."""

from pydantic import Field

from workbench.common import StrictModel
from workbench.errors import DomainError
from workbench.framework.context_policy import ContextPolicy


class TaskStep(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    agent_id: str = Field(min_length=1, max_length=36)
    instruction: str = Field(min_length=1, max_length=10000)
    depends_on: list[str] = Field(default_factory=list, max_length=12)
    input_step_keys: list[str] | None = Field(default=None, max_length=12)
    context_policy: ContextPolicy | None = None
    required_capability_ids: list[str] = Field(default_factory=list, max_length=30)


def explicit_plan(steps, members):
    by_agent = {m["agent_id"]: m for m in members}
    by_key = {s.key: s for s in steps}
    if len(by_key) != len(steps):
        raise DomainError("plan_keys", "步骤标识不能重复")
    levels, ancestors, visiting = {}, {}, set()

    def visit(key):
        if key in visiting:
            raise DomainError("plan_cycle", "步骤依赖存在循环")
        if key in levels:
            return
        if key not in by_key:
            raise DomainError("plan_dependency", "步骤依赖引用了不存在的步骤")
        visiting.add(key)
        step = by_key[key]
        reachable = set()
        for parent in step.depends_on:
            visit(parent)
            reachable.update([parent, *ancestors[parent]])
        visible = step.input_step_keys if step.input_step_keys is not None else step.depends_on
        if set(visible) - reachable:
            raise DomainError("plan_context", "可读成果必须来自控制依赖的上游步骤")
        if step.agent_id not in by_agent:
            raise DomainError("plan_agent", "步骤引用的智能体不可用")
        ancestors[key] = reachable
        levels[key] = max((levels[p] + 1 for p in step.depends_on), default=0)
        visiting.remove(key)

    for step in steps:
        visit(step.key)
    return {
        "parser": "explicit-graph-v1",
        "dependency_contract_version": 1,
        "steps": [
            {
                "key": s.key,
                "member_id": by_agent[s.agent_id]["id"],
                "name": by_agent[s.agent_id]["alias"],
                "instruction": s.instruction,
                "ordinal": levels[s.key],
                "context_policy": s.context_policy.model_dump() if s.context_policy else None,
                "required_capability_ids": s.required_capability_ids,
                "depends_on": list(dict.fromkeys(s.depends_on)),
                "input_step_keys": list(
                    dict.fromkeys(
                        s.input_step_keys if s.input_step_keys is not None else s.depends_on
                    )
                ),
            }
            for s in steps
        ],
    }


def dependencies(run, step, steps):
    definition = next((s for s in run.manifest.get("steps", []) if s["key"] == step.key), {})
    if "depends_on" in definition:
        return definition["depends_on"]
    # Preserve authorization semantics of old layer-based manifests.
    return [s.key for s in steps if s.ordinal < step.ordinal]
