"""One read model over existing engines; each agent trial owns a fresh scene and task."""

from sqlalchemy import select

from workbench.common import fingerprint, new_id
from workbench.conversations.models import ConversationExecution, Material
from workbench.conversations.registry import create_conversation, get_conversation, get_members
from workbench.conversations.schemas import (
    ConversationCreate,
    MemberCreate,
    RunSettings,
    StageUpdate,
)
from workbench.errors import Conflict, DomainError, NotFound
from workbench.experiment_center.templates import get_template
from workbench.experiments.models import ExperimentRun
from workbench.projects.models import AgentExperiment, ExperimentLink
from workbench.projects.service import get_project
from workbench.simulation.environment import EnvironmentSpec, RuleEnvironment
from workbench.simulation.sessions import (
    ComparisonCreate,
    ScenarioComparison,
    ScenarioDefinition,
    ScenarioSession,
    Strategy,
    compare,
    create_scenario,
)

TERMINAL = {"succeeded", "failed", "partial", "cancelled", "skipped"}


def center_metadata(row):
    return row.config.get("_center", {})


def project_of(kind, row):
    return row.project_id if kind == "agent" else center_metadata(row).get("project_id")


def get_record(db, kind, identity):
    model = {
        "negotiation": ExperimentRun,
        "rules": ScenarioComparison,
        "agent": AgentExperiment,
    }.get(kind)
    row = db.get(model, identity) if model else None
    if row is None:
        raise NotFound("场景实验")
    return row


def failures(spec, state):
    return [
        {"name": k, "actual": state[k], "required": v}
        for k, v in spec["goals_at_least"].items()
        if state[k] < v
    ]


def describe_agent(db, row, detail):
    from workbench.conversations.views import describe_execution

    results = []
    for trial in row.trials:
        scene = db.get(ScenarioSession, trial["scene_id"])
        execution = db.get(ConversationExecution, trial["execution_id"])
        current = (
            describe_execution(db, execution)
            if execution
            else {"status": "failed", "error": "执行记录缺失"}
        )
        spec = scene.config["environment"]
        legal = all(t["status"] == "accepted" for t in scene.trace)
        finished = current["status"] in TERMINAL
        result = {
            "plan_key": trial["plan_key"],
            "plan_name": trial["plan_name"],
            "case_index": trial["case_index"],
            "repetition": trial["repetition"],
            "case_hash": trial["case_hash"],
            "scene_id": scene.id,
            "conversation_id": trial["conversation_id"],
            "execution_id": trial["execution_id"],
            "status": current["status"],
            "error": current.get("error"),
            "goal_met": legal and not failures(spec, scene.state)
            if current["status"] == "succeeded"
            else None,
            "legal": legal if finished else None,
            "state": scene.state,
            "missing_goals": failures(spec, scene.state),
            "steps": len(scene.trace),
        }
        if detail:
            result.update(trajectory=scene.trace, execution=current)
        results.append(result)
    statuses = [r["status"] for r in results]
    status = (
        "cancel_requested"
        if any(s == "cancel_requested" for s in statuses)
        and all(s in TERMINAL or s == "cancel_requested" for s in statuses)
        else "running"
        if any(s not in TERMINAL for s in statuses)
        else "cancelled"
        if statuses and all(s == "cancelled" for s in statuses)
        else "partial"
        if any(s in {"failed", "partial", "cancelled"} for s in statuses)
        else "succeeded"
    )
    summary = []
    for plan in row.config["agent_plans"]:
        trials = [r for r in results if r["plan_key"] == plan["key"]]
        summary.append(
            {
                "key": plan["key"],
                "name": plan["name"],
                "total": len(trials),
                "legal": sum(r["legal"] is True for r in trials),
                "goal_met": sum(r["goal_met"] is True for r in trials),
                "completed": sum(r["status"] in TERMINAL for r in trials),
            }
        )
    return {
        "status": status,
        "results": summary,
        "trials": results if detail else [],
        "baseline_results": row.config.get("baseline_results", []),
        "completed_episodes": sum(s in TERMINAL for s in statuses),
        "total_episodes": len(results),
    }


def describe(db, kind, row, detail=False):
    meta = center_metadata(row)
    result = {
        "id": row.id,
        "kind": kind,
        "title": row.title,
        "project_id": project_of(kind, row),
        "created_at": row.created_at,
        "config_hash": row.config_hash,
        "mode": "智能体参与" if kind == "agent" else "规则策略对比",
        "template_title": meta.get(
            "template_title", "采购谈判" if kind == "negotiation" else "自定义规则"
        ),
        "model_cost": "按实际回执统计" if kind == "agent" else "无模型调用费用",
    }
    if kind == "negotiation":
        from workbench.experiments.service import describe_experiment

        result.update(describe_experiment(db, row, detail))
        result["results"] = [
            {
                "key": s["key"],
                "name": s["name"],
                "goal_met": s["successes"],
                "legal": s["completed"] - s["outcomes"].get("constraint_violation", 0),
                "total": s["completed"],
                "mean_buyer_utility": s["mean_buyer_utility"],
                "mean_rounds": s["mean_rounds"],
            }
            for s in result.pop("statistics")
        ]
        result["independent_cases"] = row.config["cases"]
    elif kind == "rules":
        result.update(
            status="succeeded",
            results=[{k: v for k, v in r.items() if k != "cases"} for r in row.results],
            independent_cases=len({fingerprint(c) for c in row.config["cases"]}),
            completed_episodes=sum(r["total"] for r in row.results),
            total_episodes=sum(r["total"] for r in row.results),
        )
        names = {s["key"]: s.get("name") or s["key"] for s in row.config["strategies"]}
        for r in result["results"]:
            r["name"] = names[r["key"]]
        if detail:
            result["trials"] = [
                {
                    "plan_key": r["key"],
                    "plan_name": names[r["key"]],
                    **case,
                    "missing_goals": failures(
                        row.config["cases"][case["case_index"]], case["state"]
                    ),
                }
                for r in row.results
                for case in r["cases"]
            ]
    else:
        result.update(describe_agent(db, row, detail))
        result["independent_cases"] = len({fingerprint(c) for c in row.config["cases"]})
    if detail:
        result["config"] = row.config
        result["linked_tasks"] = [
            {"id": link.conversation_id, "title": get_conversation(db, link.conversation_id).title}
            for link in db.scalars(
                select(ExperimentLink).where(
                    ExperimentLink.kind == kind, ExperimentLink.experiment_id == row.id
                )
            )
        ]
        result["result_hash"] = fingerprint(
            {k: v for k, v in result.items() if k not in {"linked_tasks", "result_hash"}}
        )
    return result


def list_records(db, project_id=None):
    results = []
    for kind, model in [
        ("negotiation", ExperimentRun),
        ("rules", ScenarioComparison),
        ("agent", AgentExperiment),
    ]:
        for row in db.scalars(select(model).order_by(model.created_at.desc())):
            project = project_of(kind, row)
            if (
                project_id == "unassigned"
                and project
                or project_id
                and project_id not in {"all", "unassigned"}
                and project != project_id
            ):
                continue
            results.append(describe(db, kind, row))
    return sorted(results, key=lambda r: r["created_at"], reverse=True)[:150]


def link_task(db, kind, identity, conversation_id):
    get_record(db, kind, identity)
    item = get_conversation(db, conversation_id)
    from workbench.issues.identity import assert_available

    assert_available(db, item)
    if item.kind != "workspace":
        raise DomainError("experiment_task", "实验结果关联到工作区任务；私聊请通过关联任务授权访问")
    existing = db.scalar(
        select(ExperimentLink).where(
            ExperimentLink.kind == kind,
            ExperimentLink.experiment_id == identity,
            ExperimentLink.conversation_id == item.id,
        )
    )
    if not existing:
        db.add(ExperimentLink(kind=kind, experiment_id=identity, conversation_id=item.id))
        db.flush()


async def create(db, data, settings, store):
    project = get_project(db, data.project_id, writable=True)
    template = get_template(db, data.template_id)
    if data.template_revision is not None and template["revision"] != data.template_revision:
        raise Conflict("场景模板已更新，请重新查看配置后运行")
    definition = template["definition"]
    meta = {
        "project_id": project.id if project else None,
        "template_id": template["id"],
        "template_title": template["title"],
        "template_revision": template["revision"],
        "template_snapshot": template,
        "version": 1,
    }
    if data.mode == "negotiation":
        if template["kind"] != "negotiation":
            raise DomainError(
                "experiment_mode", "此模板使用通用规则，请选择规则策略对比或智能体参与"
            )
        from workbench.experiments.schemas import ExperimentCreate
        from workbench.experiments.service import create_experiment

        payload = data.negotiation or ExperimentCreate(
            title=data.title,
            scenario=definition["scenario"],
            cases=definition["cases"],
            policies=definition.get("policies")
            or [
                {
                    "key": "baseline",
                    "name": "固定报价",
                    "kind": "fixed",
                    "initial_fraction": definition["initial_fraction"],
                    "concession_step": 0,
                },
                {
                    "key": "candidate",
                    "name": "逐步让步",
                    "kind": "concession",
                    "initial_fraction": definition["initial_fraction"],
                    "concession_step": definition["concession_step"],
                },
            ],
        )
        result = create_experiment(db, payload.model_copy(update={"title": data.title}))
        row = db.get(ExperimentRun, result["id"])
        kind = "negotiation"
    else:
        if template["kind"] != "rules":
            raise DomainError(
                "experiment_mode", "谈判模板目前支持内置规则策略；智能体参与请使用通用规则模板"
            )
        cases = data.cases or [EnvironmentSpec.model_validate(definition["environment"])]
        positions = data.positions or definition.get("positions", {})
        if data.mode == "agent":
            for case in cases:
                ScenarioDefinition(title=data.title, environment=case, positions=positions)
        strategies = data.strategies or [
            Strategy.model_validate(s) for s in definition.get("strategies", [])
        ]
        if data.mode == "rules":
            result = await compare(
                db,
                ComparisonCreate(
                    title=data.title,
                    cases=cases,
                    strategies=strategies,
                    repetitions=data.repetitions,
                ),
            )
            row = db.get(ScenarioComparison, result["id"])
            kind = "rules"
        else:
            row = create_agent(db, data, cases, positions, meta, settings, store)
            kind = "agent"
            row.config = {**row.config, "strategies": [s.model_dump() for s in strategies]}
            if strategies and data.include_baseline:
                from workbench.simulation.environment import SimulateArgs, simulate

                baseline = []
                for strategy in strategies:
                    trials = [
                        await simulate(SimulateArgs(environment=case, actions=strategy.actions), {})
                        for case in cases
                        for _ in range(data.repetitions)
                    ]
                    baseline.append(
                        {
                            "key": strategy.key,
                            "name": strategy.name or strategy.key,
                            "total": len(trials),
                            "legal": sum(t["legal"] for t in trials),
                            "goal_met": sum(t["goal_met"] for t in trials),
                            "cases": trials,
                        }
                    )
                row.config = {**row.config, "baseline_results": baseline}
    row.config = {**row.config, "_center": meta}
    row.config_hash = fingerprint(row.config)
    db.flush()
    if data.linked_conversation_id:
        link_task(db, kind, row.id, data.linked_conversation_id)
    return describe(db, kind, row, True)


def create_agent(db, data, cases, positions, meta, settings, store):
    from workbench.catalog.models import Agent, AgentVersion
    from workbench.conversations.inputs import actor_snapshot
    from workbench.conversations.stages import change_stage
    from workbench.framework.graph import TaskStep

    if not data.agent_plans:
        raise DomainError("experiment_agents", "请选择至少一组参与智能体及场景位置")
    if len({p.key for p in data.agent_plans}) != len(data.agent_plans):
        raise DomainError("experiment_plans", "参与方案标识不能重复")
    if len(cases) * data.repetitions * len(data.agent_plans) > 24:
        raise DomainError(
            "experiment_size", "单次最多创建24条智能体试验，请减少案例、方案或重复次数"
        )
    row = AgentExperiment(
        title=data.title,
        project_id=data.project_id,
        config={
            "cases": [c.model_dump() for c in cases],
            "positions": {
                k: v.model_dump() if hasattr(v, "model_dump") else v for k, v in positions.items()
            },
            "agent_plans": [p.model_dump() for p in data.agent_plans],
            "repetitions": data.repetitions,
            "instruction": data.instruction,
            "include_baseline": data.include_baseline,
            "environment_version": RuleEnvironment.version,
            "evaluator_version": "minimum-state-goals/1",
            "_center": meta,
        },
        config_hash="",
        trials=[],
    )
    db.add(row)
    db.flush()
    trials = []
    required = {"scenario.observe", "scenario.act"}
    for plan in data.agent_plans:
        versions = {}
        for binding in plan.bindings:
            agent = db.get(Agent, binding.agent_id)
            if not agent or agent.deleted_at is not None:
                raise NotFound("参与智能体")
            version = db.scalar(
                select(AgentVersion).where(
                    AgentVersion.agent_id == agent.id, AgentVersion.version == agent.revision
                )
            )
            if not required <= set(version.config.get("capability_ids", [])):
                raise DomainError(
                    "experiment_capability",
                    f"{agent.name} 尚未启用“观察场景”和“执行场景动作”，请在智能体功能中配置后运行",
                    409,
                )
            if binding.position not in positions:
                raise DomainError("experiment_position", "参与位置不在所选场景中")
            versions[agent.id] = version
        for index, case in enumerate(cases):
            for repetition in range(data.repetitions):
                scene = create_scenario(
                    db,
                    ScenarioDefinition(
                        title=f"{data.title} · {plan.name} · {index + 1}/{repetition + 1}",
                        environment=case,
                        positions=positions,
                    ),
                )
                steps = []
                for ordinal, binding in enumerate(plan.bindings):
                    visible = positions[binding.position]
                    observed = (
                        visible.observed_keys
                        if hasattr(visible, "observed_keys")
                        else visible["observed_keys"]
                    )
                    goals = {k: v for k, v in case.goals_at_least.items() if k in observed}
                    steps.append(
                        TaskStep(
                            key=f"actor_{ordinal}",
                            agent_id=binding.agent_id,
                            instruction=data.instruction
                            + f"\n通过场景工具查看你的位置和动作规则；可见目标：{goals}。提交动作时使用刚观察到的版本。",
                            depends_on=[f"actor_{ordinal - 1}"] if ordinal else [],
                            input_step_keys=[],
                            context_policy={"mode": "strict"},
                            required_capability_ids=sorted(required),
                        )
                    )
                task = create_conversation(
                    db,
                    ConversationCreate(
                        title=f"实验 · {data.title[:110]} · {plan.name[:30]} · {index + 1}/{repetition + 1}",
                        description=data.instruction,
                        project_id=data.project_id,
                        owner_agent_id=plan.bindings[0].agent_id,
                        members=[
                            MemberCreate(agent_version_id=versions[b.agent_id].id)
                            for b in plan.bindings
                        ],
                        run_settings=RunSettings(
                            execution_mode="auto",
                            context_policy={"mode": "strict"},
                            steps=steps,
                            scenario={
                                "session_id": scene["id"],
                                "bindings": {b.agent_id: b.position for b in plan.bindings},
                            },
                        ),
                    ),
                )
                for member in get_members(db, task.id):
                    actor = actor_snapshot(db, member, settings)
                    if actor.get("runtime_driver", {}).get(
                        "kind"
                    ) == "agent_executor" or not required <= {
                        c["id"] for c in actor["capabilities"]
                    }:
                        raise DomainError(
                            "experiment_runtime",
                            f"{member.alias} 的模型或执行驱动未提供所需场景工具，请选择支持工具调用的模型连接",
                            409,
                        )
                change_stage(
                    db,
                    task,
                    StageUpdate(stage="running", expected_revision=task.revision),
                    "experiment:" + new_id(),
                    settings,
                    store,
                )
                trials.append(
                    {
                        "plan_key": plan.key,
                        "plan_name": plan.name,
                        "case_index": index,
                        "repetition": repetition,
                        "case_hash": fingerprint(case.model_dump()),
                        "scene_id": scene["id"],
                        "conversation_id": task.id,
                        "execution_id": task.active_task_execution_id,
                    }
                )
    row.trials = trials
    return row


def cancel(db, kind, identity):
    row = get_record(db, kind, identity)
    if kind == "negotiation":
        from workbench.common import now

        if row.status in {"queued", "running"}:
            row.status = "cancelled" if row.status == "queued" else "cancel_requested"
            if row.status == "cancelled":
                row.finished_at = now()
    elif kind == "agent":
        from workbench.runtime.models import IssueRun
        from workbench.runtime.service import apply_action

        for trial in row.trials:
            execution = db.get(ConversationExecution, trial["execution_id"])
            run = (
                db.scalar(select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id))
                if execution
                else None
            )
            if run and run.status not in TERMINAL and run.status != "cancel_requested":
                apply_action(db, run.id, "cancel")
                execution.status = run.status
    return describe(db, kind, row, True)


def adopt(db, kind, identity, data, store):
    row = get_record(db, kind, identity)
    result = describe(db, kind, row, True)
    if result["status"] not in TERMINAL:
        raise Conflict("请等待实验结束后再引用结果")
    if result["result_hash"] != data.expected_hash:
        raise Conflict("实验结果已变化，请重新查看后引用")
    link_task(db, kind, identity, data.conversation_id)
    import json

    content = "# 场景实验结果（仅适用于所给规则与假设）\n" + json.dumps(
        {
            k: result[k]
            for k in [
                "id",
                "kind",
                "title",
                "config_hash",
                "result_hash",
                "results",
                "independent_cases",
                "status",
            ]
        },
        ensure_ascii=False,
        indent=2,
    )
    digest, key = store.write(content)
    existing = db.scalar(
        select(Material).where(
            Material.conversation_id == data.conversation_id, Material.content_hash == digest
        )
    )
    if existing:
        return {
            "id": existing.id,
            "name": existing.name,
            "conversation_id": existing.conversation_id,
        }
    material = Material(
        conversation_id=data.conversation_id,
        name="实验结果 · " + row.title[:180],
        content_hash=digest,
        storage_key=key,
    )
    db.add(material)
    db.flush()
    return {"id": material.id, "name": material.name, "conversation_id": material.conversation_id}
