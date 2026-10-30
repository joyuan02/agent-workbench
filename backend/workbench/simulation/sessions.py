"""Server-owned rule states; a participant sees only its declared observation."""

from copy import deepcopy

from pydantic import Field, model_validator
from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import StrictModel, fingerprint, new_id, now
from workbench.db import Base
from workbench.errors import Conflict, DomainError, NotFound
from workbench.permissions.policy import actor_for
from workbench.simulation.environment import EnvironmentSpec, RuleEnvironment


class Position(StrictModel):
    observed_keys: list[str] = Field(max_length=30)
    action_names: list[str] = Field(min_length=1, max_length=30)


class ScenarioDefinition(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    environment: EnvironmentSpec
    positions: dict[str, Position] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def valid_positions(self):
        keys, actions = set(self.environment.initial), {a.name for a in self.environment.actions}
        if any(not k or len(k) > 80 for k in self.positions):
            raise ValueError("场景位置名称长度为1–80字符")
        if any(
            set(p.observed_keys) - keys or set(p.action_names) - actions
            for p in self.positions.values()
        ):
            raise ValueError("观察和动作必须来自环境定义")
        return self


class ScenarioSession(Base):
    __tablename__ = "scenario_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict] = mapped_column(JSON)
    config_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    trace: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[float] = mapped_column(default=now)


class ScenarioComparison(Base):
    __tablename__ = "scenario_comparisons"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict] = mapped_column(JSON)
    config_hash: Mapped[str] = mapped_column(String(64))
    results: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class ObserveArgs(StrictModel):
    pass


class ActionArgs(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    expected_revision: int = Field(ge=1)


def create_scenario(session, data):
    row = ScenarioSession(
        title=data.title,
        config=data.model_dump(),
        config_hash=fingerprint(data.model_dump()),
        state=deepcopy(data.environment.initial),
    )
    session.add(row)
    session.flush()
    return describe(row)


def describe(row, detail=True):
    spec = EnvironmentSpec.model_validate(row.config["environment"])
    return {
        "id": row.id,
        "title": row.title,
        "revision": row.revision,
        "config_hash": row.config_hash,
        "positions": list(row.config["positions"]),
        "created_at": row.created_at,
        "goal_met": all(row.state[k] >= v for k, v in spec.goals_at_least.items()),
        "steps": len(row.trace),
        "max_steps": spec.max_steps,
        **({"config": row.config, "state": row.state, "trace": row.trace} if detail else {}),
        "meaning": "只描述给定规则环境，不构成现实成功率预测",
    }


def freeze_scenario(session, policy):
    if not policy.session_id:
        return None
    row = session.get(ScenarioSession, policy.session_id)
    if not row:
        raise NotFound("规则场景")
    if any(position not in row.config["positions"] for position in policy.bindings.values()):
        raise DomainError("scenario_position", "参与者位置不在所选场景中")
    return {
        "id": row.id,
        "config_hash": row.config_hash,
        "initial_revision": row.revision,
        "bindings": policy.bindings,
    }


def current_participant(session, run, step):
    snapshot = run.manifest.get("inputs", {}).get("scenario")
    if not snapshot:
        raise DomainError("scenario_missing", "本任务尚未关联场景")
    row = session.get(ScenarioSession, snapshot["id"])
    if not row or row.config_hash != snapshot["config_hash"]:
        raise DomainError("scenario_changed", "场景定义不存在或版本发生变化")
    actor = actor_for(session, run, step)
    position = snapshot["bindings"].get(actor.agent_id)
    if position not in row.config["positions"]:
        raise DomainError("scenario_participant", "当前智能体未分配到场景位置", 403)
    return row, position


def observation(row, position):
    view = row.config["positions"][position]
    visible = set(view["observed_keys"])
    spec = row.config["environment"]
    return {
        "session_id": row.id,
        "position": position,
        "revision": row.revision,
        "state": {k: row.state[k] for k in view["observed_keys"]},
        "allowed_actions": view["action_names"],
        "action_rules": [
            {
                "name": action["name"],
                "changes": {k: v for k, v in action["changes"].items() if k in visible},
                "requires_at_least": {
                    k: v for k, v in action.get("requires_at_least", {}).items() if k in visible
                },
            }
            for action in spec["actions"]
            if action["name"] in view["action_names"]
        ],
        "visible_goals": {k: v for k, v in spec["goals_at_least"].items() if k in visible},
        "remaining_steps": max(0, row.config["environment"]["max_steps"] - len(row.trace)),
    }


def observe(session, run, step):
    row, position = current_participant(session, run, step)
    return observation(row, position)


def act(session, run, step, args):
    from workbench.issues.service import lock_graph

    lock_graph(session)
    row, position = current_participant(session, run, step)
    if row.revision != args.expected_revision:
        raise Conflict("场景状态已变化，请重新观察后决定动作")
    if len(row.trace) >= row.config["environment"]["max_steps"]:
        raise DomainError("scenario_budget", "场景步数已达上限")
    if args.name not in row.config["positions"][position]["action_names"]:
        raise DomainError("scenario_action", "该位置不允许此动作", 403)
    environment = RuleEnvironment(EnvironmentSpec.model_validate(row.config["environment"]))
    transition = environment.transition(row.state, {"name": args.name})
    before = deepcopy(row.state)
    if transition["status"] == "accepted":
        row.state = transition["state"]
        row.revision += 1
    row.trace = [
        *row.trace,
        {
            "step_id": step.id,
            "position": position,
            "action": args.name,
            "before": before,
            "after": row.state,
            "status": transition["status"],
            "at": now(),
        },
    ]
    return {**observation(row, position), "action_status": transition["status"]}


def install():
    from workbench.capabilities.registry import register
    from workbench.framework.contracts import CapabilityProvider
    from workbench.resources.availability import scenario
    from workbench.resources.invocations import require_services

    async def read(args, context):
        return await require_services(context).scenario("observe", args)

    async def advance(args, context):
        return await require_services(context).scenario("act", args)

    register(
        CapabilityProvider(
            "scenario.observe",
            "1",
            "观察场景",
            "只读取本智能体场景位置的观察、动作和状态版本；不返回环境隐藏状态。",
            "场景实验",
            ObserveArgs,
            read,
            effect="read",
            resource_kind="scenario",
            availability=scenario,
        )
    )
    register(
        CapabilityProvider(
            "scenario.act",
            "1",
            "执行场景动作",
            "在当前位置允许的动作中选择，并提交观察到的状态版本；程序校验前置条件与约束。",
            "场景实验",
            ActionArgs,
            advance,
            effect="write",
            retry_safe=False,
            resource_kind="scenario",
            availability=scenario,
        )
    )


class Strategy(StrictModel):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    name: str | None = Field(default=None, max_length=100)
    actions: list[str] = Field(max_length=100)


class ComparisonCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    cases: list[EnvironmentSpec] = Field(min_length=1, max_length=20)
    strategies: list[Strategy] = Field(min_length=2, max_length=8)
    repetitions: int = Field(default=1, ge=1, le=10)

    @model_validator(mode="after")
    def unique_keys(self):
        if len({s.key for s in self.strategies}) != len(self.strategies):
            raise ValueError("策略编号不能重复")
        if any(not name or len(name) > 80 for s in self.strategies for name in s.actions):
            raise ValueError("动作名称为1–80字符")
        transitions = (
            sum(min(len(s.actions), c.max_steps) for s in self.strategies for c in self.cases)
            * self.repetitions
        )
        if transitions > 3000:
            raise ValueError("一次批量实验最多3000个状态转换，请减少案例、动作或重复次数")
        return self


async def compare(session, data):
    from workbench.simulation.environment import SimulateArgs, simulate

    results = []
    for strategy in data.strategies:
        cases = []
        for index, spec in enumerate(data.cases):
            for repetition in range(data.repetitions):
                outcome = await simulate(
                    SimulateArgs(environment=spec, actions=strategy.actions), {}
                )
                cases.append({"case_index": index, "repetition": repetition, **outcome})
        results.append(
            {
                "key": strategy.key,
                "cases": cases,
                "goal_met": sum(c["goal_met"] for c in cases),
                "legal": sum(c["legal"] for c in cases),
                "total": len(cases),
            }
        )
    config = {
        **data.model_dump(),
        "environment_version": RuleEnvironment.version,
        "evaluator_version": "minimum-state-goals/1",
        "deterministic": True,
    }
    row = ScenarioComparison(
        title=data.title, config=config, config_hash=fingerprint(config), results=results
    )
    session.add(row)
    session.flush()
    return {
        "id": row.id,
        "config_hash": row.config_hash,
        "results": results,
        "deterministic": True,
        "meaning": "相同案例下比较固定动作序列；重复运行不增加独立样本，不预测现实成功率。",
    }
