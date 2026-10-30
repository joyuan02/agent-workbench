from copy import deepcopy

from workbench.errors import NotFound
from workbench.projects.models import SceneTemplate
from workbench.simulation.sessions import ScenarioDefinition


def rule_definition(environment, strategies):
    return {
        "environment": environment,
        "strategies": strategies,
        "positions": {
            "planner": {
                "observed_keys": list(environment["initial"]),
                "action_names": [a["name"] for a in environment["actions"]],
            }
        },
    }


PROJECT = rule_definition(
    {
        "name": "项目交付",
        "initial": {"预算": 10, "进度": 0, "质量": 0},
        "lower_bounds": {"预算": 0, "进度": 0, "质量": 0},
        "goals_at_least": {"进度": 6, "质量": 6},
        "max_steps": 6,
        "actions": [
            {
                "name": "快速开发",
                "changes": {"预算": -2, "进度": 3, "质量": 1},
                "requires_at_least": {"预算": 2},
            },
            {
                "name": "稳健开发",
                "changes": {"预算": -3, "进度": 2, "质量": 3},
                "requires_at_least": {"预算": 3},
            },
            {
                "name": "测试验收",
                "changes": {"预算": -1, "质量": 2},
                "requires_at_least": {"预算": 1},
            },
        ],
    },
    [
        {"key": "FAST", "name": "只赶进度", "actions": ["快速开发", "快速开发"]},
        {
            "key": "DEV_TEST",
            "name": "开发后补测试",
            "actions": ["快速开发", "快速开发", "测试验收", "测试验收"],
        },
        {"key": "STEADY", "name": "稳健开发", "actions": ["稳健开发", "稳健开发", "稳健开发"]},
    ],
)
STOCK = rule_definition(
    {
        "name": "库存补货",
        "initial": {"资金": 8, "库存": 2, "已发货": 0},
        "lower_bounds": {"资金": 0, "库存": 0, "已发货": 0},
        "goals_at_least": {"已发货": 6},
        "max_steps": 6,
        "actions": [
            {"name": "补货", "changes": {"资金": -3, "库存": 4}, "requires_at_least": {"资金": 3}},
            {
                "name": "发货",
                "changes": {"库存": -2, "已发货": 2},
                "requires_at_least": {"库存": 2},
            },
        ],
    },
    [
        {"key": "SHIP", "name": "直接发货", "actions": ["发货", "发货", "发货"]},
        {"key": "REPLENISH", "name": "先补货再发货", "actions": ["补货", "发货", "发货", "发货"]},
    ],
)
CUSTOM = rule_definition(
    {
        "name": "自定义规则",
        "initial": {"资源": 10, "成果": 0},
        "lower_bounds": {"资源": 0},
        "goals_at_least": {"成果": 3},
        "max_steps": 10,
        "actions": [
            {"name": "执行", "changes": {"资源": -2, "成果": 1}, "requires_at_least": {"资源": 2}}
        ],
    },
    [
        {"key": "A", "name": "方案一", "actions": ["执行"]},
        {"key": "B", "name": "方案二", "actions": ["执行", "执行", "执行"]},
    ],
)
BUILTINS = [
    {
        "id": "negotiation",
        "title": "采购谈判",
        "kind": "negotiation",
        "revision": 1,
        "description": "在相同预算与底价案例中，比较固定报价和逐步让步。",
        "definition": {
            "scenario": {
                "buyer_min": 80,
                "buyer_max": 140,
                "seller_min": 65,
                "seller_max": 125,
                "max_rounds": 8,
                "seed": 42,
            },
            "cases": 30,
            "initial_fraction": 0.55,
            "concession_step": 0.07,
        },
    },
    {
        "id": "project",
        "title": "项目交付",
        "kind": "rules",
        "revision": 1,
        "description": "比较赶进度、补测试和稳健开发，检查预算、进度与规则质量分数。",
        "definition": PROJECT,
    },
    {
        "id": "inventory",
        "title": "库存补货",
        "kind": "rules",
        "revision": 1,
        "description": "比较发货顺序与补货安排，查看库存、资金和目标订单。",
        "definition": STOCK,
    },
    {
        "id": "custom",
        "title": "自定义规则",
        "kind": "rules",
        "revision": 1,
        "description": "定义整数状态、有限动作、前置条件、边界和目标。",
        "definition": CUSTOM,
    },
]


def describe_template(row):
    return {
        "id": row.id,
        "title": row.title,
        "kind": row.kind,
        "revision": row.revision,
        "project_id": row.project_id,
        "definition": row.definition,
        "builtin": False,
    }


def get_template(db, identity):
    for template in BUILTINS:
        if template["id"] == identity:
            return deepcopy({**template, "builtin": True, "project_id": None})
    row = db.get(SceneTemplate, identity)
    if row is None:
        raise NotFound("场景模板")
    return deepcopy(describe_template(row))


def validate_definition(title, kind, definition):
    if kind == "rules":
        environment = definition["environment"]
        positions = definition.get("positions") or {
            "planner": {
                "observed_keys": list(environment["initial"]),
                "action_names": [a["name"] for a in environment["actions"]],
            }
        }
        validated = ScenarioDefinition.model_validate(
            {"title": title, "environment": environment, "positions": positions}
        )
        from workbench.simulation.sessions import Strategy

        strategies = [
            Strategy.model_validate(s).model_dump() for s in definition.get("strategies", [])
        ]
        if len(strategies) < 2:
            first = validated.environment.actions[0].name
            strategies = [
                {"key": "A", "name": "方案一", "actions": [first]},
                {
                    "key": "B",
                    "name": "方案二",
                    "actions": [first] * min(3, validated.environment.max_steps),
                },
            ]
        return {
            "environment": validated.environment.model_dump(),
            "positions": {k: v.model_dump() for k, v in validated.positions.items()},
            "strategies": strategies,
        }
    from workbench.experiments.schemas import ExperimentCreate, ScenarioSpec

    scenario = ScenarioSpec.model_validate(definition.get("scenario", {}))
    initial = definition.get("initial_fraction", 0.55)
    step = definition.get("concession_step", 0.07)
    data = ExperimentCreate(
        title=title,
        scenario=scenario,
        cases=definition.get("cases", 30),
        policies=definition.get("policies")
        or [
            {
                "key": "baseline",
                "name": "固定报价",
                "kind": "fixed",
                "initial_fraction": initial,
                "concession_step": 0,
            },
            {
                "key": "candidate",
                "name": "逐步让步",
                "kind": "concession",
                "initial_fraction": initial,
                "concession_step": step,
            },
        ],
    )
    return {
        "scenario": scenario.model_dump(),
        "cases": data.cases,
        "policies": [p.model_dump() for p in data.policies],
        "initial_fraction": initial,
        "concession_step": step,
    }
