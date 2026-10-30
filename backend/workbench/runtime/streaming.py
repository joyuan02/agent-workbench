"""Throttle durable public drafts and abort calls at lifecycle boundaries."""

import asyncio
import time

from sqlalchemy import select

from workbench.common import now
from workbench.errors import DomainError
from workbench.runtime.models import IssueRun, RunStep, StepAttempt
from workbench.runtime.stream_models import StreamDraft


class DraftWriter:
    def __init__(self, store, lease, attempt_id):
        self.store, self.lease, self.attempt_id = store, lease, attempt_id
        self.content, self.state, self.metrics, self.usage = "", "connecting", {}, {}
        self.last_flush, self.last_size, self.sequence = 0, 0, 0
        self.attachment_state, self.media = None, None

    async def event(self, event):
        kind = event["kind"]
        if kind == "content":
            self.content += event.get("delta", "")
        elif "content" in event:
            self.content = event["content"]
        if kind not in ("data", "heartbeat"):
            self.state = kind
        if kind in ("data", "thinking", "content", "tool_pending"):
            self.metrics.setdefault("first_" + kind + "_seconds", round(event.get("elapsed", 0), 3))
        if kind == "heartbeat":
            self.metrics["last_heartbeat_seconds"] = round(event.get("elapsed", 0), 3)
        self.metrics["elapsed_seconds"] = round(event.get("elapsed", 0), 3)
        if "request_sent" in event:
            self.metrics["request_sent"] = event["request_sent"]
        if "input_submitted" in event:
            self.metrics["input_submitted"] = event["input_submitted"]
        if event.get("input_submitted") is True:
            self.attachment_state = "sent"
        if "attachment_state" in event and self.attachment_state != "sent":
            self.attachment_state = event["attachment_state"]
        if "media_inputs" in event:
            self.media = event["media_inputs"]
        if "usage" in event:
            self.usage = event["usage"]
        self.flush(
            force=kind in ("complete", "incomplete", "cancelled", "paused")
            or event.get("input_submitted") is True
            or "media_inputs" in event
        )

    def flush(self, *, force=False):
        clock = time.monotonic()
        if (
            not force
            and clock - self.last_flush < 0.5
            and len(self.content) - self.last_size < 8192
        ):
            return
        with self.store.database.transaction() as session:
            self.store.guard(session, self.lease)
            attempt = session.get(StepAttempt, self.attempt_id)
            from workbench.attachments.observations import observe_input

            observe_input(session, self.attempt_id, state=self.attachment_state, media=self.media)
            draft = session.get(StreamDraft, self.attempt_id)
            if draft is None:
                draft = StreamDraft(attempt_id=attempt.id, step_id=attempt.step_id)
                session.add(draft)
            self.sequence += 1
            draft.sequence, draft.state, draft.content = self.sequence, self.state, self.content
            draft.metrics, draft.usage, draft.updated_at = (
                dict(self.metrics),
                dict(self.usage),
                now(),
            )
        self.last_flush, self.last_size = clock, len(self.content)


async def complete_observed(provider, request, store, lease, attempt_id):
    writer = DraftWriter(store, lease, attempt_id)
    writer.flush(force=True)
    task = asyncio.create_task(provider.complete({**request, "_on_stream": writer.event}))
    try:
        from workbench.runtime.control import controlled_await

        result = await controlled_await(task, store, lease)
        # Demo and non-observing test providers still have the same durable contract.
        await writer.event(
            {
                "kind": "complete",
                "content": result.content,
                "usage": result.usage,
                "elapsed": writer.metrics.get("elapsed_seconds", 0),
                "attachment_state": "not_sent" if result.provider == "demo" else "unknown",
                **{
                    k: result.diagnostics[k]
                    for k in ("request_sent", "input_submitted", "media_inputs")
                    if k in result.diagnostics
                },
            }
        )
        from dataclasses import replace

        return replace(result, diagnostics={**result.diagnostics, **writer.metrics})
    except DomainError as exc:
        completed = (
            task.result()
            if task.done() and not task.cancelled() and task.exception() is None
            else None
        )
        if exc.code == "execution_interrupted" and completed and not completed.tool_calls:
            # Keep a terminal answer as an unpublished draft. An explicit resume may
            # publish it after rechecking the frozen inputs and current authority.
            writer.content, writer.usage = completed.content, completed.usage
            exc.details = {
                **exc.details,
                "completed_result": {
                    "provider": completed.provider,
                    "diagnostics": completed.diagnostics,
                },
                "usage": completed.usage,
            }
        if exc.code == "execution_interrupted":
            writer.state = (
                "cancelled"
                if exc.details.get("execution_status") == "cancel_requested"
                else "paused"
            )
        if not writer.content:
            writer.content = exc.details.get("partial_response", "")
        if writer.state not in ("cancelled", "paused"):
            writer.state = "incomplete"
        writer.flush(force=True)
        exc.details = {
            **exc.details,
            "partial_response": writer.content,
            "meaningful_output": exc.details.get("meaningful_output", False)
            or bool(writer.content)
            or any(
                k in writer.metrics
                for k in ("first_thinking_seconds", "first_tool_pending_seconds")
            ),
            "diagnostics": {**exc.details.get("diagnostics", {}), **writer.metrics},
            "request_sent": writer.metrics.get("request_sent"),
        }
        raise
    except BaseException:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if writer.state not in ("incomplete", "cancelled", "paused"):
            writer.state = "incomplete"
            writer.flush(force=True)
        raise


def describe_streams(session, conversation_id):
    rows = session.execute(
        select(StreamDraft, StepAttempt, RunStep, IssueRun)
        .join(StepAttempt, StepAttempt.id == StreamDraft.attempt_id)
        .join(RunStep, RunStep.id == StreamDraft.step_id)
        .join(IssueRun, IssueRun.id == RunStep.issue_run_id)
        .where(IssueRun.conversation_id == conversation_id)
        .order_by(StepAttempt.started_at.desc())
        .limit(60)
    ).all()
    result = []
    for draft, attempt, step, run in reversed(rows):
        # Formal deliveries are rendered from canonical messages, never both.
        if step.status == "succeeded":
            continue
        actor = next(
            (a for a in run.manifest.get("participants", []) if a["slot"] == step.slot), {}
        )
        state = draft.state
        if attempt.status == "unknown" or (
            run.status in ("failed", "cancelled", "paused") and attempt.status == "started"
        ):
            state = "incomplete"
        result.append(
            {
                "attempt_id": attempt.id,
                "step_id": step.id,
                "sequence": draft.sequence,
                "state": state,
                "content": draft.content,
                "metrics": draft.metrics,
                "usage": draft.usage,
                "author_name": actor.get("name", step.slot),
                "created_at": attempt.started_at,
                "updated_at": draft.updated_at,
                "attempt_status": attempt.status,
                "error": attempt.error,
            }
        )
    return result
