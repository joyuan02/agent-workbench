"""Task lifecycle: one serialized gate for drag/drop, start and automatic review."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.common import fingerprint, new_id
from workbench.config import Settings
from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    TaskCycle,
    TaskTransition,
)
from workbench.conversations.registry import get_members
from workbench.conversations.schemas import RunSettings, StageUpdate, TaskRequest
from workbench.conversations.service import activate_execution, submit_message
from workbench.errors import Conflict, DomainError
from workbench.issues.service import lock_graph
from workbench.permissions.policy import write_audit
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.models import ACTIVE_STATUSES, Artifact, IssueRun, RunStep
from workbench.runtime.service import apply_action


def execution_run(session: Session, execution: ConversationExecution) -> IssueRun | None:
    return (
        session.scalar(select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id))
        if execution.workflow_id
        else None
    )


def configuration_hash(session: Session, item: Conversation) -> str:
    return fingerprint(
        {
            "description": item.description,
            "mentions": item.description_mentions,
            "owner": item.owner_agent_id,
            "settings": item.run_settings,
            "members": [
                {
                    "id": m.id,
                    "instructions": m.instructions,
                    "mentions": m.instruction_mentions,
                    "channel": m.channel_id,
                }
                for m in get_members(session, item.id)
                if m.instructions or m.instruction_mentions or m.channel_id
            ],
        }
    )


def pending_executions(session: Session, item: Conversation) -> list[ConversationExecution]:
    rows = list(
        session.scalars(
            select(ConversationExecution)
            .where(ConversationExecution.conversation_id == item.id)
            .order_by(ConversationExecution.created_at, ConversationExecution.id)
        )
    )
    for execution in rows:
        run = execution_run(session, execution)
        if run:
            execution.status, execution.error = run.status, run.error
    return [e for e in rows if e.status in (*ACTIVE_STATUSES, "draft")]


def stop_execution(
    session: Session, execution: ConversationExecution, *, cancel: bool = False
) -> None:
    run = execution_run(session, execution)
    status = run.status if run else execution.status
    if status not in ACTIVE_STATUSES:
        return
    if run:
        if cancel and status != "cancel_requested":
            apply_action(session, run.id, "cancel")
        elif not cancel and status in ("queued", "running", "waiting_dependencies"):
            apply_action(session, run.id, "pause")
        execution.status = run.status
    else:
        execution.status = "cancelled" if cancel else "paused"


def resume_execution(session: Session, execution: ConversationExecution) -> None:
    run = execution_run(session, execution)
    if run:
        if run.status == "paused":
            from workbench.runtime.execution_policy import protected

            if protected(run):
                from workbench.conversations.continuation import continue_protected

                item = session.get(Conversation, execution.conversation_id)
                continue_protected(session, item, execution, run)
                return
            apply_action(session, run.id, "resume")
        elif run.status == "pause_requested":
            # A drag back may race an in-flight HTTP response. The stage lock and
            # runtime row update serialize this reversal without claiming a new run.
            run.status = "running"
        execution.status = run.status
    elif execution.status == "paused":
        execution.status = "queued"


def record_transition(
    session: Session,
    item: Conversation,
    old: str,
    target: str,
    key: str,
    digest: str,
    execution_ids: list[str],
) -> TaskTransition:
    transition = TaskTransition(
        conversation_id=item.id,
        request_key=key,
        request_hash=digest,
        from_stage=old,
        to_stage=target,
        execution_ids=execution_ids,
    )
    session.add(transition)
    item.stage = target
    item.revision += 1
    write_audit(
        session,
        "task.stage",
        "变更任务阶段",
        {"conversation_id": item.id, "from": old, "to": target, "execution_ids": execution_ids},
    )
    return transition


def change_stage(
    session: Session,
    item: Conversation,
    data: StageUpdate,
    key: str,
    settings: Settings,
    store: ArtifactStore,
) -> Conversation:
    lock_graph(session)
    session.refresh(item)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    digest = fingerprint(data.model_dump())
    previous = session.scalar(
        select(TaskTransition).where(
            TaskTransition.conversation_id == item.id, TaskTransition.request_key == key
        )
    )
    if previous:
        if previous.request_hash != digest:
            raise Conflict("同一请求标识不能用于不同的阶段操作")
        return item
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, item.id)
    if item.kind != "workspace":
        raise DomainError("task_only", "私聊不使用任务阶段")
    if data.stage == "running":
        from workbench.runtime.protocol import require_compatible_workers

        require_compatible_workers(session)
    if item.revision != data.expected_revision:
        # An already running task is idempotent even if another start won the race.
        if data.stage == "running" and item.stage == "running":
            session.add(
                TaskTransition(
                    conversation_id=item.id,
                    request_key=key,
                    request_hash=digest,
                    from_stage=item.stage,
                    to_stage=item.stage,
                    execution_ids=[],
                )
            )
            return item
        raise Conflict("任务已变化，请刷新后重试")
    if item.archived and data.stage == "running":
        raise Conflict("请先恢复已归档的任务")
    old = item.stage
    if old == data.stage:
        session.add(
            TaskTransition(
                conversation_id=item.id,
                request_key=key,
                request_hash=digest,
                from_stage=old,
                to_stage=old,
                execution_ids=[],
            )
        )
        return item
    if data.stage == "completed":
        from workbench.assurance.service import require_task_acceptance

        require_task_acceptance(session, item)
    pending = pending_executions(session, item)
    if data.stage == "running" and any(e.status == "cancel_requested" for e in pending):
        raise Conflict("上次运行正在取消，请等待结束后再开始")
    legacy_runs = (
        list(
            session.scalars(
                select(IssueRun).where(
                    IssueRun.issue_id == item.issue_id,
                    IssueRun.conversation_id.is_(None),
                    IssueRun.status.in_(ACTIVE_STATUSES),
                )
            )
        )
        if item.issue_id
        else []
    )
    ids = []
    if data.stage != "running":
        for run in legacy_runs:
            if data.stage == "completed" and run.status != "cancel_requested":
                apply_action(session, run.id, "cancel")
            elif run.status in ("running", "queued", "waiting_dependencies"):
                apply_action(session, run.id, "pause")
        for execution in pending:
            stop_execution(session, execution, cancel=data.stage == "completed")
        if data.stage == "completed":
            for execution in pending:
                if execution.status == "draft":
                    execution.status = "cancelled"
    else:
        from workbench.memory.service import touch

        touch(session, item)
        item.stage = "running"
        for run in legacy_runs:
            if run.status == "paused":
                apply_action(session, run.id, "resume")
        drafts = [e for e in pending if e.status == "draft"]
        active = [e for e in pending if e.status in ACTIVE_STATUSES]
        changed = bool(
            item.last_start_hash and item.last_start_hash != configuration_hash(session, item)
        )
        carry = []
        if active and (drafts or changed):
            for execution in active:
                run = execution_run(session, execution)
                if run:
                    carry.extend(
                        session.scalars(
                            select(Artifact.id)
                            .join(RunStep, RunStep.id == Artifact.producer_step_id)
                            .where(
                                Artifact.issue_run_id == run.id,
                                RunStep.phase != "gate",
                                Artifact.is_current.is_(True),
                            )
                            .order_by(Artifact.created_at)
                        )
                    )
                stop_execution(session, execution, cancel=True)
            active = []
        for execution in active:
            resume_execution(session, execution)
            ids.append(execution.id)
        from workbench.conversations.task_plan import current_plan

        previous_plan = current_plan(session, item)
        previous_run = execution_run(session, previous_plan) if previous_plan else None
        previous_delivered = (
            previous_plan
            and (previous_run.status if previous_run else previous_plan.status) == "succeeded"
        )
        if not active and not legacy_runs and (not item.active_cycle_id or previous_delivered):
            cycle = TaskCycle(
                conversation_id=item.id,
                max_calls=RunSettings.model_validate(item.run_settings).max_calls,
                execution_mode=RunSettings.model_validate(item.run_settings).execution_mode,
            )
            session.add(cycle)
            session.flush()
            item.active_cycle_id = cycle.id
        for execution in drafts:
            request = TaskRequest.model_validate(execution.plan["request"])
            activate_execution(session, item, execution, request, settings, store)
            ids.append(execution.id)
        if not active and not drafts and not legacy_runs:
            from workbench.conversations.recovery import retry_execution
            from workbench.conversations.task_plan import current_plan

            current = current_plan(session, item)
            current_run = execution_run(session, current) if current else None
            if current and (current_run.status if current_run else current.status) in (
                "failed",
                "partial",
            ):
                retry_execution(session, item, current, settings)
                ids.append(current.id)
                active = [current]
        if not active and not drafts and not legacy_runs:
            options = RunSettings.model_validate(item.run_settings)
            request = TaskRequest(
                content=item.description if item.description.strip() else item.title,
                mentions=item.description_mentions if item.description.strip() else [],
                context_mode=options.context_mode,
                max_calls=options.max_calls,
                execution_mode=options.execution_mode,
                steps=options.steps,
                artifact_ids=carry[-20:],
            )
            execution = submit_message(session, item, request, "stage:" + new_id(), settings, store)
            ids.append(execution.id)
        item.last_start_hash = configuration_hash(session, item)
    record_transition(session, item, old, data.stage, key, digest, ids)
    session.flush()
    return item


def reconcile_task_stages(session: Session) -> None:
    lock_graph(session)
    for item in session.scalars(
        select(Conversation).where(
            Conversation.kind == "workspace", Conversation.stage == "running"
        )
    ):
        executions = list(
            session.scalars(
                select(ConversationExecution).where(
                    ConversationExecution.conversation_id == item.id
                )
            )
        )
        work = [e for e in executions if e.plan.get("steps")]
        legacy = (
            list(
                session.scalars(
                    select(IssueRun)
                    .where(IssueRun.issue_id == item.issue_id, IssueRun.conversation_id.is_(None))
                    .order_by(IssueRun.created_at)
                )
            )
            if item.issue_id
            else []
        )
        if not work:
            if (
                legacy
                and legacy[-1].status == "succeeded"
                and not any(r.status in ACTIVE_STATUSES for r in legacy)
            ):
                record_transition(session, item, "running", "review", "system:" + new_id(), "", [])
            continue
        from workbench.conversations.task_plan import current_plan

        current = current_plan(session, item)
        relevant = [
            e
            for e in work
            if not e.plan.get("superseded_by")
            and e.plan.get("scope") != "independent"
            and (
                e.id == item.active_task_execution_id
                or e.plan.get("cycle_id") == item.active_cycle_id
            )
        ]
        for execution in relevant:
            run = execution_run(session, execution)
            if run:
                execution.status, execution.error = run.status, run.error
        active = any(e.status in (*ACTIVE_STATUSES, "draft") for e in executions) or any(
            r.status in ACTIVE_STATUSES for r in legacy
        )
        delivered = bool(current and current.status == "succeeded") and all(
            e.status == "succeeded" for e in relevant
        )
        if delivered and not active:
            # Verify durable steps and handoffs as well as the aggregate run flag.
            runs = [execution_run(session, e) for e in relevant]
            unsettled = any(
                r
                and (
                    any(
                        h["status"] in ("pending", "denied") for h in r.manifest.get("handoffs", [])
                    )
                    or session.scalar(
                        select(RunStep.id)
                        .where(
                            RunStep.issue_run_id == r.id,
                            RunStep.status.not_in(("succeeded", "skipped")),
                        )
                        .limit(1)
                    )
                )
                for r in runs
            )
            if not unsettled:
                record_transition(session, item, "running", "review", "system:" + new_id(), "", [])
