from dataclasses import dataclass

from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session

from workbench.common import now
from workbench.conversations.runtime_gate import execution_allowed
from workbench.db import Database
from workbench.errors import BudgetExhausted, DomainError, LeaseLost
from workbench.runtime.models import IssueRun, RunStep, StepAttempt, WorkflowRun
from workbench.runtime.service import emit


@dataclass(frozen=True)
class Lease:
    run_id: str
    owner: str
    token: int


class RuntimeStore:
    def __init__(self, database: Database, lease_seconds: int):
        self.database = database
        self.lease_seconds = lease_seconds

    def claim(self, owner: str) -> Lease | None:
        with self.database.transaction() as session:
            candidate = session.scalar(
                select(IssueRun)
                .where(
                    or_(
                        IssueRun.status == "queued",
                        (IssueRun.status.in_(("running", "pause_requested", "cancel_requested")))
                        & (IssueRun.lease_expires_at < now()),
                    )
                )
                .order_by(IssueRun.created_at)
                .limit(1)
            )
            if candidate is None:
                return None
            # Cancellation must settle even after the task gate closes (deletion
            # or a manual stage change). Otherwise an expired cancellation lease
            # would become a resumable paused run.
            if candidate.status != "cancel_requested" and not execution_allowed(session, candidate):
                candidate.status = "paused"
                return None
            previous_token = candidate.lease_token
            claimed = session.execute(
                update(IssueRun)
                .where(
                    IssueRun.id == candidate.id,
                    IssueRun.lease_token == previous_token,
                    or_(IssueRun.status == "queued", IssueRun.lease_expires_at < now()),
                )
                .values(
                    last_active_at=now(),
                    lease_owner=owner,
                    lease_token=previous_token + 1,
                    lease_expires_at=now() + self.lease_seconds,
                    status="running" if candidate.status == "queued" else candidate.status,
                )
            )
            if claimed.rowcount != 1:
                return None
            # A crashed call's remote billing is unknown; do not refund its reservation.
            interrupted_with_output = False
            for step in session.scalars(
                select(RunStep).where(
                    RunStep.issue_run_id == candidate.id, RunStep.status == "running"
                )
            ):
                step.status = "pending"
                for attempt in session.scalars(
                    select(StepAttempt).where(
                        StepAttempt.step_id == step.id, StepAttempt.status == "started"
                    )
                ):
                    attempt.status = "unknown"
                    attempt.finished_at = now()
                    attempt.error = "上次 Worker 中断；远端调用结果未知，已保留调用消耗"
                    from workbench.runtime.stream_models import StreamDraft

                    draft = session.get(StreamDraft, attempt.id)
                    if (
                        not draft
                        or draft.metrics.get("request_sent") is not False
                        or (
                            draft.content
                            or any(
                                k in draft.metrics
                                for k in ("first_thinking_seconds", "first_tool_pending_seconds")
                            )
                        )
                    ):
                        if draft:
                            draft.state = "incomplete"
                        step.status = "failed"
                        interrupted_with_output = True
                    else:
                        self.refund_unsent(session, candidate, attempt)
            if interrupted_with_output and candidate.status == "running":
                candidate.status, candidate.finish_reason = "failed", "stream_interrupted"
                candidate.error = (
                    "Worker 中断后远端调用结果未知；已保存记录，请手动重试以避免重复消耗"
                )
                candidate.finished_at, candidate.lease_expires_at = now(), None
                return None
            emit(
                session,
                candidate.workflow_run_id,
                candidate.id,
                "lease_acquired",
                token=previous_token + 1,
            )
            return Lease(candidate.id, owner, previous_token + 1)

    def guard(self, session: Session, lease: Lease) -> IssueRun:
        updated = session.execute(
            update(IssueRun)
            .where(
                IssueRun.id == lease.run_id,
                IssueRun.lease_owner == lease.owner,
                IssueRun.lease_token == lease.token,
                IssueRun.status.in_(("running", "pause_requested", "cancel_requested")),
            )
            .values(lease_expires_at=now() + self.lease_seconds)
        )
        if updated.rowcount != 1:
            raise LeaseLost()
        run = session.get(IssueRun, lease.run_id, populate_existing=True)
        clock = now()
        if run.last_active_at is not None:
            run.active_elapsed_seconds += max(0, clock - run.last_active_at)
        run.last_active_at = clock
        return run

    def observe(self, session: Session, lease: Lease) -> IssueRun:
        run = session.scalar(
            select(IssueRun)
            .where(
                IssueRun.id == lease.run_id,
                IssueRun.lease_owner == lease.owner,
                IssueRun.lease_token == lease.token,
                IssueRun.status.in_(("running", "pause_requested", "cancel_requested")),
            )
            .execution_options(populate_existing=True)
        )
        if run is None:
            raise LeaseLost()
        return run

    def heartbeat(self, lease: Lease) -> None:
        with self.database.transaction() as session:
            self.guard(session, lease)

    def boundary(self, lease: Lease) -> bool:
        with self.database.transaction() as session:
            run = self.guard(session, lease)
            if run.status == "running" and not execution_allowed(session, run):
                run.status = "pause_requested"
            if run.status not in ("pause_requested", "cancel_requested"):
                return False
            target = "paused" if run.status == "pause_requested" else "cancelled"
            run.status = target
            run.lease_expires_at = None
            if target == "cancelled":
                run.finish_reason = "user_cancelled"
                run.finished_at = now()
            emit(session, run.workflow_run_id, run.id, target)
            return True

    def reserve_attempt(self, lease: Lease, step_id: str, request: dict) -> str | None:
        with self.database.transaction() as session:
            run = self.guard(session, lease)
            if run.status != "running" or not execution_allowed(session, run):
                return None
            if run.active_elapsed_seconds >= run.manifest.get("execution_limits", {}).get(
                "total_timeout_seconds", 3600
            ):
                raise DomainError("task_time_budget", "任务累计运行时间已达上限，已有成果保留")
            step = session.get(RunStep, step_id)
            if step.status == "succeeded":
                return None
            from workbench.conversations.review_notes import notes_for_step

            if {n.id for n in notes_for_step(session, run, step)} != set(
                request.get("note_ids", [])
            ):
                return None
            from workbench.conversations.models import TaskCycle
            from workbench.runtime.execution_policy import automatic

            auto = automatic(run.manifest["config"])

            if cycle_id := run.manifest.get("cycle_id"):
                cycle_auto = TaskCycle.execution_mode == "auto"
                reserved = session.execute(
                    update(TaskCycle)
                    .where(
                        TaskCycle.id == cycle_id,
                        cycle_auto | (TaskCycle.used_calls < TaskCycle.max_calls),
                    )
                    .values(
                        used_calls=TaskCycle.used_calls + 1,
                        max_calls=case(
                            (
                                cycle_auto & (TaskCycle.used_calls >= TaskCycle.max_calls),
                                TaskCycle.used_calls + 1,
                            ),
                            else_=TaskCycle.max_calls,
                        ),
                    )
                )
                if reserved.rowcount != 1:
                    raise BudgetExhausted()
            max_issue_calls = run.manifest["config"]["max_calls"]
            global_update = session.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == run.workflow_run_id,
                    True if auto else WorkflowRun.used_calls < WorkflowRun.max_calls,
                )
                .values(
                    used_calls=WorkflowRun.used_calls + 1,
                    **(
                        {
                            "max_calls": case(
                                (
                                    WorkflowRun.used_calls >= WorkflowRun.max_calls,
                                    WorkflowRun.used_calls + 1,
                                ),
                                else_=WorkflowRun.max_calls,
                            )
                        }
                        if auto
                        else {}
                    ),
                )
            )
            local_update = session.execute(
                update(IssueRun)
                .where(
                    IssueRun.id == run.id,
                    True if auto else IssueRun.used_calls < max_issue_calls,
                    IssueRun.lease_token == lease.token,
                )
                .values(used_calls=IssueRun.used_calls + 1)
            )
            if global_update.rowcount != 1 or local_update.rowcount != 1:
                raise BudgetExhausted()
            step.attempt_count += 1
            step.status = "running"
            attempt = StepAttempt(step_id=step.id, number=step.attempt_count, request=request)
            session.add(attempt)
            session.flush()
            from workbench.attachments.observations import record_inputs

            record_inputs(session, attempt, request)
            from workbench.conversations.review_notes import bind_notes

            bind_notes(session, run, step, request, attempt)
            if not step.input_bindings.get("frozen"):
                step.input_bindings = request.get(
                    "step_input_bindings", {"frozen": True, "upstream": {}, "notes": []}
                )
            emit(
                session,
                run.workflow_run_id,
                run.id,
                "step_started",
                step=step.key,
                slot=step.slot,
                phase=step.phase,
                attempt=step.attempt_count,
            )
            return attempt.id

    def refund_unsent(self, session, run, attempt):
        from workbench.conversations.models import TaskCycle

        if attempt.status == "not_sent":
            return
        run.used_calls = max(0, run.used_calls - 1)
        workflow = session.get(WorkflowRun, run.workflow_run_id)
        workflow.used_calls = max(0, workflow.used_calls - 1)
        cycle_id = run.manifest.get("cycle_id")
        if cycle_id:
            cycle = session.get(TaskCycle, cycle_id)
            cycle.used_calls = max(0, cycle.used_calls - 1)
        attempt.status = "not_sent"
        from workbench.attachments.observations import observe_input

        observe_input(session, attempt.id, state="not_sent")

    def fail_attempt(
        self, lease: Lease, attempt_id: str, message: str, details: dict | None = None
    ) -> None:
        with self.database.transaction() as session:
            run = self.guard(session, lease)
            attempt = session.get(StepAttempt, attempt_id)
            attempt.status = "failed"
            attempt.error = message
            if details:
                from workbench.runtime.failures import failure_record

                attempt.response = details.get("partial_response", "")
                attempt.usage = details.get("usage", {})
                attempt.tool_response = {
                    **attempt.tool_response,
                    "completed_result": details.get("completed_result"),
                    "failure": failure_record(details.get("code"), message, details),
                    "code": details.get("code"),
                    "diagnostics": {
                        **details.get("diagnostics", {}),
                        "error_code": details.get("code"),
                    },
                }
            if details and (
                details.get("request_sent") is False
                or details.get("diagnostics", {}).get("request_sent") is False
            ):
                self.refund_unsent(session, run, attempt)
            attempt.finished_at = now()
            step = session.get(RunStep, attempt.step_id)
            step.status = "failed"
            emit(session, run.workflow_run_id, run.id, "step_failed", step=step.key, error=message)

    def finish(self, lease: Lease, status: str, reason: str, error: str | None = None) -> None:
        with self.database.transaction() as session:
            run = self.guard(session, lease)
            if run.status == "cancel_requested":
                status, reason = "cancelled", "user_cancelled"
            elif run.status == "pause_requested":
                status, reason = "paused", "pause_requested"
            run.status = status
            run.error = error
            run.finish_reason = reason
            run.finished_at = None if status == "paused" else now()
            if status != "paused":
                from workbench.memory.service import record_finish

                record_finish(session, run)
            run.lease_expires_at = None
            emit(
                session,
                run.workflow_run_id,
                run.id,
                "run_finished",
                status=status,
                reason=reason,
                error=error,
            )
