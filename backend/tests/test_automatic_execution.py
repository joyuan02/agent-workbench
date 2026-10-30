"""Execute real scheduling and tool receipts against isolated, fake-model databases."""

from copy import deepcopy

import pytest
from sqlalchemy import select

from tests.test_conversations import finish
from tests.test_framework import call_result, final, role
from tests.test_task_recovery import action
from tests.test_task_stages import detail, stage, task
from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.registry import register
from workbench.common import StrictModel
from workbench.conversations.dispatch import dispatch_pending
from workbench.conversations.models import TaskCycle
from workbench.conversations.schemas import RunSettings, TaskRequest
from workbench.errors import DomainError
from workbench.framework.contracts import CapabilityProvider
from workbench.runtime.models import IssueRun, RunEvent, RunStep, WorkflowRun
from workbench.runtime.providers import DemoProvider


def current(client, item):
    return detail(client, item)["executions"][0]


def start(client, owner, **kwargs):
    item = task(client, owner, **kwargs)
    stage(client, item, "running")
    return item, current(client, item)["id"]


def test_new_policy_defaults_auto_and_explicit_legacy_limits_stay_custom():
    assert RunSettings().execution_mode == "auto"
    assert RunSettings.model_validate({"max_calls": 12}).execution_mode == "custom"
    assert TaskRequest(content="执行", max_calls=1).execution_mode == "custom"
    assert TaskRequest(content="执行", max_calls=1, execution_mode="auto").execution_mode == "auto"


@pytest.mark.asyncio
async def test_auto_completes_more_than_twelve_calls_and_keeps_every_counter(
    client, database, settings, monkeypatch
):
    count = 0

    async def complete(_self, request):
        nonlocal count
        count += 1
        return (
            call_result("cap_calculate", {"expression": f"{count} + 1"}, f"call-{count}")
            if count <= 13
            else final()
        )

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item, eid = start(client, role(client, capabilities=["calculate"]))
    await finish(database, settings, [eid])
    result = current(client, item)
    assert result["status"] == "succeeded" and result["used_calls"] == 14
    assert result["execution_policy"]["mode"] == "auto"
    assert result["execution_policy"]["call_limit"] is None
    assert detail(client, item)["stage"] == "review"
    with database.transaction() as db:
        cycle = db.scalar(select(TaskCycle))
        assert cycle.execution_mode == "auto" and cycle.used_calls == 14 and cycle.max_calls >= 14
        assert len(list(db.scalars(select(CapabilityOperation)))) == 13


@pytest.mark.asyncio
async def test_custom_limit_pauses_and_one_click_preserves_receipt_and_idempotency(
    client, database, settings, monkeypatch
):
    calls = 0

    async def complete(_self, request):
        nonlocal calls
        calls += 1
        return call_result("cap_calculate", {"expression": "6 * 7"}) if calls == 1 else final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item, eid = start(
        client, role(client, capabilities=["calculate"]), run_settings={"max_calls": 1}
    )
    await finish(database, settings, [eid])
    paused = current(client, item)
    assert paused["status"] == "paused" and paused["can_continue"]
    assert paused["finish_reason"] == "budget_exhausted"
    assert paused["continuation"]["additional_calls"] == 1
    with database.transaction() as db:
        ids = list(db.scalars(select(CapabilityOperation.id)))
    response = action(client, eid, "continue", "continue-once")
    assert response.status_code == 200, response.text
    assert action(client, eid, "continue", "continue-once").status_code == 200
    assert action(client, eid, "continue", "double-click").status_code == 200
    await finish(database, settings, [eid])
    result = current(client, item)
    assert result["status"] == "succeeded" and calls == 2
    assert result["used_calls"] == result["max_calls"] == 2
    with database.transaction() as db:
        assert list(db.scalars(select(CapabilityOperation.id))) == ids
        assert (
            len(list(db.scalars(select(RunEvent).where(RunEvent.kind == "execution_continued"))))
            == 1
        )
        assert db.scalar(select(TaskCycle)).used_calls == 2


@pytest.mark.asyncio
async def test_time_protection_extends_only_time_preserving_elapsed_and_calls(
    client, database, settings, monkeypatch
):
    monkeypatch.setattr(DemoProvider, "complete", lambda *args: None)
    item, eid = start(
        client, role(client), run_settings={"execution_mode": "auto", "total_timeout_seconds": 30}
    )
    with database.transaction() as db:
        dispatch_pending(db)
        db.scalar(select(IssueRun)).active_elapsed_seconds = 31
    await finish(database, settings, [eid])
    paused = current(client, item)
    assert paused["status"] == "paused" and paused["finish_reason"] == "task_time_budget"
    assert paused["used_calls"] == 0
    response = action(client, eid, "continue", "more-time")
    assert response.status_code == 200, response.text
    after = response.json()
    assert after["execution_policy"]["elapsed_seconds"] >= 31
    assert after["execution_policy"]["time_limit_seconds"] >= 61
    assert (
        action(client, eid, "continue", "more-time").json()["execution_policy"][
            "time_limit_seconds"
        ]
        == after["execution_policy"]["time_limit_seconds"]
    )

    async def complete(_self, request):
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    await finish(database, settings, [eid])
    assert current(client, item)["status"] == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rounds,repeated,reason", [(3, True, "repeated_tool_calls"), (16, False, "tool_round_limit")]
)
async def test_tool_protection_resumes_pending_turn_without_repeating_applied_writes(
    client, database, settings, monkeypatch, rounds, repeated, reason
):
    count = 0

    async def complete(_self, request):
        nonlocal count
        count += 1
        expression = "6 * 7" if repeated else f"{count} * 7"
        return (
            call_result("cap_calculate", {"expression": expression}, f"call-{count}")
            if count <= rounds
            else final()
        )

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item, eid = start(client, role(client, capabilities=["calculate"]))
    await finish(database, settings, [eid])
    paused = current(client, item)
    assert paused["status"] == "paused" and paused["finish_reason"] == reason
    with database.transaction() as db:
        existing = set(db.scalars(select(CapabilityOperation.id)))
        assert len(existing) == rounds - 1
    assert action(client, eid, "continue", "continue-tools").status_code == 200
    await finish(database, settings, [eid])
    assert current(client, item)["status"] == "succeeded"
    assert count == rounds + 1
    with database.transaction() as db:
        operations = list(db.scalars(select(CapabilityOperation)))
        assert len(operations) == rounds and existing < {o.id for o in operations}


@pytest.mark.asyncio
async def test_three_safe_failures_pause_then_explicit_continue_uses_same_steps(
    client, database, settings, monkeypatch
):
    count, failing = 0, True

    async def complete(_self, request):
        nonlocal count
        count += 1
        if failing:
            raise DomainError("provider_connection", "模拟连接失败", details={"retry_safe": True})
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    monkeypatch.setattr("workbench.channels.retry.backoff", lambda *_: 0)
    item, eid = start(client, role(client))
    await finish(database, settings, [eid])
    paused = current(client, item)
    assert paused["status"] == "paused" and paused["finish_reason"] == "repeated_provider_failures"
    assert count == 3
    failing = False
    assert action(client, eid, "continue", "continue-connection").status_code == 200
    await finish(database, settings, [eid])
    result = current(client, item)
    assert result["status"] == "succeeded" and result["used_calls"] == 4
    assert result["steps"][0]["attempt_count"] == 4


@pytest.mark.asyncio
async def test_unknown_external_receipt_blocks_continuation_and_preserves_limits(
    client, database, settings, monkeypatch
):
    async def complete(_self, request):
        return call_result("cap_calculate", {"expression": "6 * 7"})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item, eid = start(
        client, role(client, capabilities=["calculate"]), run_settings={"max_calls": 1}
    )
    await finish(database, settings, [eid])
    with database.transaction() as db:
        db.scalar(select(CapabilityOperation)).status = "unknown"
    response = action(client, eid, "continue", "unknown")
    assert response.status_code == 409 and "回执" in response.json()["message"]
    assert current(client, item)["max_calls"] == 1
    assert current(client, item)["status"] == "paused"


@pytest.mark.asyncio
async def test_legacy_frozen_run_keeps_partial_limit_behavior(
    client, database, settings, monkeypatch
):
    async def complete(_self, request):
        return call_result("cap_calculate", {"expression": "6 * 7"})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item, eid = start(
        client, role(client, capabilities=["calculate"]), run_settings={"max_calls": 1}
    )
    with database.transaction() as db:
        dispatch_pending(db)
        run = db.scalar(select(IssueRun))
        manifest = deepcopy(run.manifest)
        manifest.pop("execution_policy_version")
        manifest["config"].pop("execution_mode")
        run.manifest = manifest
    await finish(database, settings, [eid])
    result = current(client, item)
    assert result["status"] == "partial" and not result["can_continue"]
    assert result["execution_policy"]["mode"] == "custom"


@pytest.mark.asyncio
async def test_continue_keeps_successful_upstream_and_historical_actions_are_rejected(
    client, database, settings, monkeypatch
):
    calls = []

    async def complete(_self, request):
        calls.append(request["actor_name"])
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    owner, reviewer = role(client, "第一阶段"), role(client, "第二阶段")
    item, eid = start(
        client,
        owner,
        description="先形成方案，完成后 @第二阶段 审查",
        run_settings={"execution_mode": "custom", "max_calls": 2},
    )
    with database.transaction() as db:
        dispatch_pending(db)
        cycle = db.scalar(select(TaskCycle))
        cycle.max_calls = 1
    await finish(database, settings, [eid])
    assert calls == [owner["name"]]
    assert current(client, item)["progress"] == {"delivered": 1, "total": 2}
    before_limit = current(client, item)["max_calls"]
    assert action(client, eid, "continue", "continue-chain").status_code == 200
    assert current(client, item)["max_calls"] == before_limit
    await finish(database, settings, [eid])
    assert calls == [owner["name"], reviewer["name"]]
    assert [s["attempt_count"] for s in current(client, item)["steps"]] == [1, 1]
    assert action(client, eid, "continue", "finished").status_code == 409


@pytest.mark.asyncio
async def test_continue_replays_a_real_write_receipt_without_running_it_twice(
    client, database, settings, monkeypatch
):
    writes = []

    async def invoke(_args, context):
        from workbench.permissions.policy import write_audit

        with database.transaction() as db:
            write_audit(db, "test.continue.write", "自制写操作验收", {})
        writes.append(context["operation_id"])
        return {"saved": True}

    register(
        CapabilityProvider(
            "test_continue_write",
            "1",
            "继续写操作验收",
            "验收",
            "测试",
            StrictModel,
            invoke,
            effect="write",
            retry_safe=False,
        )
    )
    calls = 0

    async def complete(_self, request):
        nonlocal calls
        calls += 1
        return call_result("cap_test_continue_write", {}) if calls == 1 else final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item, eid = start(
        client, role(client, capabilities=["test_continue_write"]), run_settings={"max_calls": 1}
    )
    await finish(database, settings, [eid])
    assert current(client, item)["status"] == "paused" and len(writes) == 1
    assert action(client, eid, "continue", "write-continue").status_code == 200
    await finish(database, settings, [eid])
    assert current(client, item)["status"] == "succeeded" and len(writes) == 1
    from workbench.permissions.models import AuditEntry

    with database.transaction() as db:
        assert (
            len(
                list(
                    db.scalars(select(AuditEntry).where(AuditEntry.action == "test.continue.write"))
                )
            )
            == 1
        )


@pytest.mark.asyncio
async def test_retry_auto_run_above_legacy_watermark_never_shrinks_counter_or_changes_frozen_mode(
    client, database, settings, monkeypatch
):
    item, eid = start(client, role(client))
    with database.transaction() as db:
        dispatch_pending(db)
        run = db.scalar(select(IssueRun))
        run.used_calls, run.status = 65, "failed"
        db.scalar(select(RunStep)).status = "failed"
        workflow = db.get(WorkflowRun, run.workflow_run_id)
        workflow.used_calls, workflow.max_calls = 65, 65
        cycle = db.scalar(select(TaskCycle))
        cycle.used_calls, cycle.max_calls = 65, 65
        from workbench.conversations.models import Conversation

        room = db.get(Conversation, item["id"])
        room.run_settings = {**room.run_settings, "execution_mode": "custom", "max_calls": 60}

    async def complete(_self, request):
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = action(client, eid, "retry", "above-watermark")
    assert response.status_code == 200, response.text
    assert response.json()["execution_policy"]["mode"] == "auto"
    await finish(database, settings, [eid])
    assert current(client, item)["used_calls"] == 66
    assert current(client, item)["status"] == "succeeded"
