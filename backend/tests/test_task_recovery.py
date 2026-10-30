import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests
from tests.test_task_stages import detail, message, role, stage, task
from workbench.errors import DomainError
from workbench.runtime.models import Artifact, RunStep, StepAttempt
from workbench.runtime.providers import ModelResult


def action(client, execution, operation, key="action", **extra):
    return client.post(
        "/api/conversation-executions/" + execution + "/actions",
        json={"action": operation, **extra},
        headers={"Idempotency-Key": key},
    )


@pytest.mark.asyncio
async def test_retry_message_preserves_chain_inputs_and_refreshes_current_model(
    client, database, settings, monkeypatch
):
    calls = []
    fail = True

    async def complete(self, request):
        nonlocal fail
        calls.append(request["actor_name"])
        if request["actor_name"] == "恢复乙" and fail:
            fail = False
            raise DomainError(
                "provider_output_limit",
                "达到输出上限",
                details={
                    "partial_response": "未完成片段",
                    "usage": {"completion_tokens": 2000},
                    "diagnostics": {"finish_reason": "length"},
                },
            )
        return ModelResult("OUTPUT-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner, middle = role(client, "恢复甲"), role(client, "恢复乙")
    role(client, "恢复丙")
    item = task(client, owner, "先起草，完成后 @恢复乙 审查，然后 @恢复丙 综合")
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    failed = detail(client, item)
    assert failed["stage"] == "running"
    assert failed["task_progress"] == {"delivered": 1, "total": 3}
    assert next(p for p in failed["participants"] if p["name"] == "恢复乙")["state"] == "failed"
    steps = failed["executions"][0]["steps"]
    assert steps[1]["attempts"][0]["partial_response"] == "未完成片段"
    with database.transaction() as db:
        assert len(list(db.scalars(select(Artifact)))) == 1
    config = {**middle["config"], "model": {**middle["config"]["model"], "max_output_tokens": 6000}}
    assert (
        client.post(
            "/api/agents/" + middle["id"] + "/versions",
            json={"name": middle["name"], "expected_revision": 1, "config": config},
        ).status_code
        == 201
    )
    preview = client.post(
        "/api/conversations/" + item["id"] + "/plan", json={"content": "@恢复乙 重试"}
    ).json()
    assert preview["operation"] == "retry" and len(preview["steps"]) == 3
    receipt = message(client, item, "@恢复乙 重试", "retry-chain")
    assert receipt["target_execution_id"] == eid
    assert message(client, item, "@恢复乙 重试", "retry-chain")["id"] == receipt["id"]
    await finish(database, settings, [eid])
    assert calls == ["恢复甲", "恢复乙", "恢复乙", "恢复丙"]
    final = detail(client, item)
    assert final["stage"] == "review" and final["active_task_execution_id"] == eid
    assert final["call_budget"]["used"] == 4
    recorded = requests(database, eid)
    assert recorded[2]["model_spec"]["max_output_tokens"] == 6000
    assert "OUTPUT-恢复甲" in recorded[2]["messages"][-1]["content"]
    assert "未完成片段" not in recorded[2]["messages"][-1]["content"]
    assert len(final["executions"][1]["steps"][1]["attempts"]) == 2


@pytest.mark.asyncio
async def test_side_question_success_does_not_hide_failed_task_and_retry_can_start_from_review(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        if request["actor_name"] == "失败负责人":
            raise DomainError("failure", "需要修复")
        return ModelResult("独立回复", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "失败负责人")
    role(client, "旁路专家")
    item = task(client, owner)
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    side = message(
        client,
        item,
        "@旁路专家 单独答复一个问题",
        "side",
        intent="independent",
        context_mode="independent",
    )
    await finish(database, settings, [side["id"]])
    assert detail(client, item)["stage"] == "running"
    stage(client, item, "review")
    result = action(client, eid, "retry")
    assert result.status_code == 200, result.text
    assert detail(client, item)["stage"] == "running"
    assert action(client, eid, "retry").json()["id"] == eid
    assert action(client, eid, "cancel").status_code == 409  # request key collision
    assert detail(client, item)["call_budget"]["used"] == 2


@pytest.mark.asyncio
async def test_rerun_versions_only_descendants_and_preserves_parallel_branch_context(
    client, database, settings, monkeypatch
):
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        return ModelResult("OUTPUT-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "分支甲")
    for name in ["分支乙", "分支丙", "分支丁"]:
        role(client, name)
    item = task(client, owner, "先起草，完成后 @分支乙 分析 和 @分支丙 反驳，然后 @分支丁 综合")
    stage(client, item, "running")
    original = detail(client, item)["executions"][0]
    await finish(database, settings, [original["id"]])
    old = detail(client, item)["executions"][0]
    source = next(s for s in old["steps"] if s["name"] == "分支乙")
    result = action(client, old["id"], "rerun", step_key=source["key"])
    assert result.status_code == 200, result.text
    replay = result.json()
    assert replay["id"] != old["id"]
    assert action(client, old["id"], "rerun", step_key=source["key"]).json()["id"] == replay["id"]
    await finish(database, settings, [replay["id"]])
    assert calls.count("分支甲") == calls.count("分支丙") == 1
    assert calls.count("分支乙") == calls.count("分支丁") == 2
    rerun_request = requests(database, replay["id"])[0]
    assert "OUTPUT-分支甲" in rerun_request["messages"][-1]["content"]
    assert "OUTPUT-分支丙" not in rerun_request["messages"][-1]["content"]
    assert detail(client, item)["stage"] == "review"
    assert action(client, old["id"], "retry", "stale").status_code == 409


@pytest.mark.asyncio
async def test_budget_exhaustion_never_automatically_enters_review(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        return ModelResult("阶段成果", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "额度负责人")
    item = task(client, owner, run_settings={"max_calls": 1})
    first = message(client, item, "第一件事")
    stage(client, item, "running")
    second = message(client, item, "第二件事", "second")
    await finish(database, settings, [first["id"], second["id"]])
    assert detail(client, item)["stage"] == "running"
    result = action(client, second["id"], "retry")
    assert result.status_code == 422 and result.json()["code"] == "budget_exhausted"


@pytest.mark.asyncio
async def test_selected_parallel_retry_does_not_repeat_other_failed_or_successful_nodes(
    client, database, settings, monkeypatch
):
    calls = []
    fail = {"并行乙", "并行丙"}

    async def complete(self, request):
        name = request["actor_name"]
        calls.append(name)
        if name in fail:
            raise DomainError("failure", "分支失败")
        return ModelResult("OUTPUT-" + name, {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "并行甲")
    for name in ["并行乙", "并行丙", "并行丁"]:
        role(client, name)
    item = task(client, owner, "先分析，完成后 @并行乙 支持 和 @并行丙 反驳，然后 @并行丁 综合")
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    steps = detail(client, item)["executions"][0]["steps"]
    fail.clear()
    first = next(s for s in steps if s["name"] == "并行乙")
    assert action(client, eid, "retry", "retry-b", step_key=first["key"]).status_code == 200
    await finish(database, settings, [eid])
    assert calls.count("并行甲") == calls.count("并行丙") == 1
    assert calls.count("并行乙") == 2 and "并行丁" not in calls
    assert detail(client, item)["stage"] == "running"
    second = next(s for s in steps if s["name"] == "并行丙")
    assert action(client, eid, "retry", "retry-c", step_key=second["key"]).status_code == 200
    await finish(database, settings, [eid])
    assert calls.count("并行丙") == 2 and calls.count("并行丁") == 1
    assert detail(client, item)["stage"] == "review"


@pytest.mark.asyncio
async def test_retry_replays_applied_tool_once_and_rerun_blocks_duplicate_writes(
    client, database, settings, monkeypatch
):
    from tests.test_permissions import change, policy, tool_model
    from workbench.runtime.providers import DemoProvider

    owner = role(client, "恢复工具专家")
    policy(client, owner)
    tool_model(monkeypatch, change("重试只创建一次"))
    base = DemoProvider.complete
    failed = False

    async def complete(self, request):
        nonlocal failed
        if any(m.get("role") == "tool" for m in request["messages"]) and not failed:
            failed = True
            raise DomainError("provider_output_limit", "交付时达到上限")
        return await base(self, request)

    monkeypatch.setattr(DemoProvider, "complete", complete)
    item = task(client, owner)
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    assert action(client, eid, "retry").status_code == 200
    await finish(database, settings, [eid])
    assert len([a for a in client.get("/api/agents").json() if a["name"] == "重试只创建一次"]) == 1
    operations = client.get("/api/permissions/operations").json()
    assert len(operations) == 1 and operations[0]["status"] == "applied"
    step = detail(client, item)["executions"][0]["steps"][0]
    assert (
        action(client, eid, "rerun", "no-duplicate-write", step_key=step["key"]).status_code == 409
    )


@pytest.mark.asyncio
async def test_approval_wait_keeps_task_running_and_participant_waiting(
    client, database, settings, monkeypatch
):
    from tests.test_permissions import change, policy, tool_model
    from tests.test_task_stages import tick_until
    from workbench.worker import Worker

    owner = role(client, "确认等待专家")
    policy(client, owner, mode="ask")
    tool_model(monkeypatch, change("等待后创建"))
    item = task(client, owner)
    stage(client, item, "running")
    worker = Worker(database, settings)
    await tick_until(
        worker,
        lambda: any(
            e["finish_reason"] == "approval_required" for e in detail(client, item)["executions"]
        ),
    )
    await worker.tick()
    waiting = detail(client, item)
    assert waiting["stage"] == "running"
    assert waiting["participants"][0]["state"] == "human_input"
    op = client.get("/api/permissions/operations").json()[0]
    response = client.post(
        "/api/permissions/operations/" + op["id"] + "/decision",
        json={"decision": "approve", "expected_digest": op["digest"]},
    )
    assert response.status_code == 200, response.text
    await finish(database, settings, [waiting["executions"][0]["id"]])
    assert detail(client, item)["stage"] == "review"


@pytest.mark.asyncio
async def test_new_round_is_explicit_keeps_history_and_disables_retry_of_old_round(
    client, database, settings, monkeypatch
):
    fail = True

    async def complete(self, request):
        if fail:
            raise DomainError("failure", "失败")
        return ModelResult("新的成果", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, role(client, "轮次负责人"))
    stage(client, item, "running")
    first = detail(client, item)["executions"][0]
    await finish(database, settings, [first["id"]])
    fail = False
    new = message(
        client, item, "新一轮重新分析", "new-round", intent="new_round", context_mode="independent"
    )
    await finish(database, settings, [new["id"]])
    final = detail(client, item)
    assert final["stage"] == "review" and final["active_task_execution_id"] == new["id"]
    assert final["call_budget"]["used"] == 1
    assert len(final["executions"]) == 2
    assert not next(e for e in final["executions"] if e["id"] == first["id"])["can_retry"]
    assert action(client, first["id"], "retry").status_code == 409


@pytest.mark.asyncio
async def test_increased_budget_resumes_without_refunding_consumed_calls(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        return ModelResult("成果", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "扩额甲")
    item = task(client, owner, run_settings={"max_calls": 1})
    first = message(client, item, "第一件事")
    stage(client, item, "running")
    second = message(client, item, "第二件事", "budget-second")
    eid = second["id"]
    await finish(database, settings, [first["id"], eid])
    current = detail(client, item)
    assert current["call_budget"] == {"used": 1, "max": 1}
    response = client.patch(
        "/api/conversations/" + item["id"],
        json={
            "title": current["title"],
            "description": current["description"],
            "owner_agent_id": owner["id"],
            "expected_revision": current["revision"],
            "run_settings": {"max_calls": 3},
        },
    )
    assert response.status_code == 200, response.text
    assert action(client, eid, "retry").status_code == 200
    await finish(database, settings, [eid])
    assert detail(client, item)["call_budget"] == {"used": 2, "max": 3}
    assert detail(client, item)["stage"] == "review"


@pytest.mark.asyncio
async def test_retry_recovers_failure_before_attempt_without_repeating_upstream(
    client, database, settings, monkeypatch
):
    from workbench.runtime.executor import refresh_step_actor

    failed = False

    def interrupted(session, run, step, options):
        nonlocal failed
        if step.ordinal == 1 and not failed:
            failed = True
            raise DomainError("channel_disabled", "下一位成员的运行时不可用")
        return refresh_step_actor(session, run, step, options)

    monkeypatch.setattr("workbench.runtime.executor.refresh_step_actor", interrupted)
    owner = role(client, "输入边界甲")
    role(client, "输入边界乙")
    item = task(client, owner, "先起草，完成后 @输入边界乙 审查")
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    assert action(client, eid, "retry").status_code == 200
    await finish(database, settings, [eid])
    final = detail(client, item)
    assert final["stage"] == "review"
    assert [s["attempt_count"] for s in final["executions"][0]["steps"]] == [1, 1]


@pytest.mark.asyncio
async def test_historical_failed_attempt_without_response_is_readable(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        raise DomainError("failure", "旧记录没有回复片段")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, role(client, "历史空回复"))
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    with database.transaction() as db:
        attempt = db.scalar(select(StepAttempt).join(RunStep, RunStep.id == StepAttempt.step_id))
        attempt.response = None
    response = client.get("/api/conversations/" + item["id"])
    assert response.status_code == 200, response.text
    assert response.json()["executions"][0]["steps"][0]["attempts"][0]["partial_response"] == ""
