import asyncio

import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests, send, space
from tests.test_task_stages import detail, tick_until
from workbench.conversations.dispatch import dispatch_pending
from workbench.conversations.models import ConversationExecution
from workbench.errors import DomainError
from workbench.runtime.models import IssueRun, RunStep, StepAttempt
from workbench.runtime.providers import ModelResult
from workbench.runtime.store import RuntimeStore
from workbench.runtime.stream_models import StreamDraft
from workbench.worker import Worker


@pytest.mark.asyncio
async def test_partial_no_auto_retry_no_successor_manual_retry_separate_attempt(
    client, database, settings, monkeypatch
):
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        if len(calls) == 1:
            await request["_on_stream"]({"kind": "content", "delta": "半份正文", "elapsed": 1})
            raise DomainError("provider_connection", "流中断", 502)
        return ModelResult("新的完整正文", {"input_tokens": 10, "output_tokens": 5}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client, names=("A", "B"))
    execution = send(client, item, "@A 起草，然后 @B 审查")
    await finish(database, settings, [execution["id"]])
    state = detail(client, item)
    assert state["executions"][0]["status"] == "failed" and calls == ["A"]
    draft = state["stream_drafts"][0]
    assert draft["content"] == "半份正文" and draft["state"] == "incomplete"
    assert state["executions"][0]["steps"][1]["attempt_count"] == 0
    retry = client.post(
        "/api/conversation-executions/" + execution["id"] + "/actions", json={"action": "retry"}
    )
    assert retry.status_code == 200, retry.text
    await finish(database, settings, [execution["id"]])
    assert calls == ["A", "A", "B"]
    state = detail(client, item)
    assert state["executions"][0]["status"] == "succeeded"
    assert all(
        "半份正文" not in m["content"] for m in state["messages"] if m["role"] == "assistant"
    )
    assert "半份正文" not in str(requests(database, execution["id"])[-1]["messages"])


@pytest.mark.asyncio
async def test_cancel_aborts_inflight_preserves_draft_and_does_not_publish(
    client, database, settings, monkeypatch
):
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def complete(self, request):
        await request["_on_stream"]({"kind": "content", "delta": "取消前草稿", "elapsed": 1})
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client, names=("A",))
    execution = send(client, item, "@A 完成")
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    client.post(
        "/api/conversation-executions/" + execution["id"] + "/actions", json={"action": "cancel"}
    )
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "cancelled")
    assert cancelled.is_set()
    state = detail(client, item)
    assert not [m for m in state["messages"] if m["artifact_id"]]
    assert state["stream_drafts"][0]["content"] == "取消前草稿"


def test_worker_restart_with_partial_output_waits_for_manual_retry(client, database, settings):
    item = space(client, names=("A",))
    execution = send(client, item, "@A 完成")
    with database.transaction() as db:
        dispatch_pending(db)
        current = db.get(ConversationExecution, execution["id"])
        run = db.scalar(select(IssueRun).where(IssueRun.workflow_run_id == current.workflow_id))
        step = db.scalar(select(RunStep).where(RunStep.issue_run_id == run.id))
        run.status = "running"
        run.lease_owner = "dead"
        run.lease_token = 1
        run.lease_expires_at = 0
        step.status = "running"
        step.attempt_count = 1
        attempt = StepAttempt(step_id=step.id, number=1, request={})
        db.add(attempt)
        db.flush()
        db.add(
            StreamDraft(
                attempt_id=attempt.id,
                step_id=step.id,
                content="重启前片段",
                state="content",
                metrics={"first_content_seconds": 1},
            )
        )
    store = RuntimeStore(database, settings.lease_seconds)
    assert store.claim("new-worker") is None
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.conversation_id == item["id"]))
        assert run.status == "failed" and run.finish_reason == "stream_interrupted"
        assert len(list(db.scalars(select(StepAttempt)))) == 1
