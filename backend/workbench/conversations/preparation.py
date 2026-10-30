"""Expose planned roles before start without joining members or spending calls."""

from workbench.conversations.routing import resolve_plan
from workbench.conversations.schemas import RunSettings, TaskRequest
from workbench.errors import DomainError


def prepared_activity(session, item, result):
    try:
        options = RunSettings.model_validate(item.run_settings)
        plan, members = resolve_plan(
            session,
            item,
            TaskRequest(
                content=item.description or item.title,
                mentions=item.description_mentions if item.description else [],
                max_calls=options.max_calls,
                execution_mode=options.execution_mode,
                steps=options.steps,
            ),
        )
    except DomainError:
        return
    from workbench.conversations.preflight import warnings_for

    result["preflight_warnings"] = warnings_for(session, item, plan)
    by_id = {m["id"]: m for m in members}
    visible = {p["member_id"]: p for p in result["participants"]}
    for step in plan["steps"]:
        if step.get("gate"):
            continue
        member = by_id[step["member_id"]]
        if member["id"] not in visible:
            visible[member["id"]] = {
                "member_id": member["id"],
                "agent_id": member["agent_id"],
                "name": member["alias"],
                "state": "idle",
                "reason": "等待开始运行",
                "steps": [],
            }
        visible[member["id"]]["steps"].append(
            {
                **step,
                "state": "idle",
                "status": "pending",
                "reason": "等待开始运行",
                "execution_id": "prepared",
                "run_id": None,
                "can_retry": False,
            }
        )
    result["participants"] = list(visible.values())
    result["task_progress"] = {"delivered": 0, "total": len(plan["steps"])}
