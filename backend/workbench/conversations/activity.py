"""Task-local, read-only activity projection shared by execution cards and sidebar."""

from sqlalchemy import select

from workbench.common import now
from workbench.conversations.models import Message
from workbench.runtime.delivery_checks import receipt_only
from workbench.runtime.delivery_publication import input_staleness
from workbench.runtime.models import AgentRun, Artifact, RunStep, StepAttempt


def step_details(session, execution, run):
    stored = (
        {s.key: s for s in session.scalars(select(RunStep).where(RunStep.issue_run_id == run.id))}
        if run
        else {}
    )
    actors = (
        {
            a.slot: a.snapshot
            for a in session.scalars(select(AgentRun).where(AgentRun.issue_run_id == run.id))
        }
        if run
        else {}
    )
    attempt_map = {}
    artifact_map = {}
    if stored:
        for attempt in session.scalars(
            select(StepAttempt)
            .where(StepAttempt.step_id.in_([s.id for s in stored.values()]))
            .order_by(StepAttempt.number)
        ):
            attempt_map.setdefault(attempt.step_id, []).append(attempt)
        artifact_map = {
            a.producer_step_id: a
            for a in session.scalars(
                select(Artifact).where(
                    Artifact.issue_run_id == run.id, Artifact.is_current.is_(True)
                )
            )
        }
    bodies = (
        dict(
            session.execute(
                select(Message.artifact_id, Message.content).where(
                    Message.artifact_id.in_([a.id for a in artifact_map.values()])
                )
            ).all()
        )
        if artifact_map
        else {}
    )
    output = []
    for definition in execution.plan["steps"]:
        step = stored.get(definition["key"])
        attempts = attempt_map.get(step.id, []) if step else []
        artifact = artifact_map.get(step.id) if step else None
        status = step.status if step else "pending"
        blockers = [
            k
            for k in definition.get("depends_on", definition["input_step_keys"])
            if k not in stored or stored[k].status not in ("succeeded", "skipped")
        ]
        state, reason = status, ""
        if status == "succeeded":
            state, reason = "delivered", "本步骤已交付"
        elif status == "skipped":
            state, reason = "skipped", "条件未满足，已跳过"
        elif (
            run
            and run.status == "paused"
            and run.finish_reason
            in (
                "budget_exhausted",
                "task_time_budget",
                "tool_round_limit",
                "repeated_tool_calls",
                "repeated_provider_failures",
            )
        ):
            state, reason = "paused", run.error or "运行保护已暂停，已有进度保留"
        elif status == "failed":
            state, reason = (
                "failed",
                attempts[-1].error if attempts else (run.error if run else "执行失败"),
            )
        elif run and run.finish_reason == "approval_required":
            state, reason = "human_input", "等待确认平台变更"
        elif run and run.finish_reason == "budget_exhausted":
            state, reason = "blocked", "调用额度耗尽"
        elif (
            run
            and run.status == "running"
            and run.lease_expires_at
            and run.lease_expires_at < now()
        ):
            state, reason = "recovering", "工作进程连接中断，等待恢复"
        elif status == "running":
            from workbench.runtime.stream_models import StreamDraft

            draft = session.get(StreamDraft, attempts[-1].id) if attempts else None
            state, reason = (
                ("queued", "等待运行时请求名额；尚未发送")
                if draft and draft.state == "queued"
                else ("running", "正在调用模型")
            )
        elif (run and run.status in ("paused", "pause_requested")) or execution.status == "paused":
            state, reason = "paused", "执行已暂停"
        elif run and run.status == "cancelled":
            state, reason = "cancelled", "执行已取消"
        elif execution.status == "draft":
            state, reason = "idle", "等待开始运行"
        elif blockers:
            state, reason = (
                "waiting",
                "等待 "
                + "、".join(d["name"] for d in execution.plan["steps"] if d["key"] in blockers),
            )
        elif run and run.status == "failed":
            state, reason = "blocked", "前序执行失败，后续安排已保留"
        else:
            state, reason = "queued", "等待调度"
        delivery_missing = bool(artifact and receipt_only(bodies.get(artifact.id, "")))
        actor = actors.get(definition["member_id"], {})
        model = actor.get("agent_config", {}).get("model", {})
        output.append(
            {
                **definition,
                "id": step.id if step else None,
                "agent_id": actor.get("agent_id"),
                "status": status,
                "state": state,
                "reason": reason,
                "artifact_id": artifact.id if artifact else None,
                "delivery_status": "missing"
                if delivery_missing
                else "submitted"
                if artifact
                else "pending",
                "stale_inputs": input_staleness(session, artifact) if artifact else [],
                "reused_from": artifact.validation.get("reused_from") if artifact else None,
                "model": model.get("model") or model.get("provider", ""),
                "runtime": (actor.get("channel") or {}).get("name", ""),
                "attempt_count": step.attempt_count if step else 0,
                "started_at": attempts[-1].started_at if attempts else None,
                "finished_at": attempts[-1].finished_at if attempts else None,
                "attempts": [
                    {
                        "number": a.number,
                        "status": a.status,
                        "error": a.error,
                        "started_at": a.started_at,
                        "finished_at": a.finished_at,
                        "usage": a.usage,
                        "diagnostics": a.tool_response.get("diagnostics", {}),
                        "partial_response": (a.response or "")[:12000]
                        if a.status == "failed"
                        else "",
                    }
                    for a in attempts
                ],
            }
        )
    return output


def participant_activity(item, members, executions):
    relevant = [
        e
        for e in executions
        if not e.get("superseded_by")
        and (e["id"] == item.active_task_execution_id or e.get("cycle_id") == item.active_cycle_id)
    ]
    if item.kind == "private":
        relevant = executions[:1]
    priorities = {
        "running": 0,
        "recovering": 1,
        "human_input": 2,
        "failed": 3,
        "queued": 4,
        "waiting": 5,
        "blocked": 6,
        "paused": 7,
        "idle": 8,
        "delivered": 9,
        "skipped": 10,
        "cancelled": 11,
    }
    result = []
    for member in members:
        steps = [
            {
                **s,
                "execution_id": e["id"],
                "run_id": e["run_id"],
                "can_retry": e.get("can_retry", False),
            }
            for e in relevant
            for s in e["steps"]
            if s["member_id"] == member["id"] and not s.get("gate")
        ]
        primary = min(steps, key=lambda s: priorities.get(s["state"], 20)) if steps else None
        result.append(
            {
                "member_id": member["id"],
                "agent_id": member["agent_id"],
                "name": member["alias"],
                "state": primary["state"] if primary else "idle",
                "reason": primary["reason"] if primary else "当前没有待执行步骤",
                "steps": steps,
            }
        )
    return result
