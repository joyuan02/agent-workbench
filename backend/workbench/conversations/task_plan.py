"""Task identity and explicit recovery intent, independent of model output."""

import re

from sqlalchemy import select

from workbench.conversations.mentions import bind_mentions, command_text
from workbench.conversations.models import ConversationExecution
from workbench.conversations.routing import candidates
from workbench.errors import Conflict
from workbench.runtime.models import IssueRun

RECOVERY = re.compile(
    r"^(重试|再试一次|继续(?:执行|任务)?|开始(?:执行|运行)?)(?:吧|一下)?[。.!！]?$", re.I
)


def execution_run(session, execution):
    return (
        session.scalar(select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id))
        if execution and execution.workflow_id
        else None
    )


def current_plan(session, item):
    return (
        session.get(ConversationExecution, item.active_task_execution_id)
        if item.active_task_execution_id
        else None
    )


def recovery_intent(session, item, data):
    if item.kind != "workspace" or data.intent != "auto" or not data.execute:
        return None
    # New material is a new input, never an implicit retry with the old snapshot.
    if data.attachment_refs or data.material_ids or data.artifact_ids or data.message_ids:
        return None
    current = current_plan(session, item)
    if not current:
        return None
    members = candidates(session, item)
    text, members = bind_mentions(data.content, [m.model_dump() for m in data.mentions], members)
    text = command_text(text).strip()
    selected = set()
    for member in sorted(members, key=lambda m: -len(m["alias"])):
        for alias in [member["alias"], *member.get("routing_aliases", [])]:
            token = "@" + alias
            if token in text:
                selected.add(member["id"])
                text = text.replace(token, "")
    if not RECOVERY.fullmatch(text.strip()):
        return None
    run = execution_run(session, current)
    status = run.status if run else current.status
    action = (
        "retry"
        if status in ("failed", "partial")
        else "resume"
        if status == "paused"
        else "continue"
    )
    if action == "continue" and status not in (
        "queued",
        "running",
        "waiting_dependencies",
        "pause_requested",
    ):
        raise Conflict("当前安排已交付或取消；请使用‘从此步重跑’或选择‘新一轮’")
    if selected and not any(s["member_id"] in selected for s in current.plan["steps"]):
        raise Conflict("所选智能体不在当前任务安排中，请选择独立提问或新一轮")
    return {"action": action, "execution": current, "member_ids": selected}


def register_plan(session, item, execution, data):
    if item.kind != "workspace":
        return
    current = current_plan(session, item)
    run = execution_run(session, current)
    finished = current and (run.status if run else current.status) == "succeeded"
    # A side question never clears a blocking failure in the main arrangement.
    if data.intent == "new_round" or (data.intent == "auto" and (not current or finished)):
        if current and current.id != execution.id:
            current.plan = {**current.plan, "superseded_by": execution.id}
        item.active_task_execution_id = execution.id
        execution.plan = {**execution.plan, "scope": "task"}
    else:
        execution.plan = {
            **execution.plan,
            "scope": "independent" if data.intent == "independent" else "followup",
        }


def recoverable_in_current_round(item, execution):
    return (
        item.kind != "workspace"
        or not item.active_cycle_id
        or execution.id == item.active_task_execution_id
        or execution.plan.get("cycle_id") == item.active_cycle_id
    )
