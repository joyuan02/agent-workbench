import asyncio

import pytest

from tests.test_conversations import finish
from tests.test_task_lifecycle import delete_task
from tests.test_task_stages import detail, role, stage, task, tick_until
from workbench.runtime.providers import ModelResult
from workbench.worker import Worker


@pytest.mark.asyncio
async def test_history_records_actual_invocations_and_keeps_task_code_after_delete(
    client, database, settings
):
    owner, next_role = role(client, "历史甲"), role(client, "历史乙")
    item = task(client, owner, "先分析，完成后 @历史乙 审查，然后 @历史甲 修订")
    assert client.get("/api/agents/" + owner["id"] + "/history").json()["items"] == []
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    response = client.get("/api/agents/" + owner["id"] + "/history?limit=1")
    assert response.status_code == 200, response.text
    first = response.json()
    assert len(first["items"]) == 1 and first["next_cursor"]
    newest = first["items"][0]
    assert newest["task_code"] == item["task_code"]
    assert newest["source"]["kind"] == "planned_handoff"
    second = client.get(
        "/api/agents/" + owner["id"] + "/history",
        params={"cursor": first["next_cursor"], "limit": 1},
    ).json()
    assert second["items"][0]["id"] != newest["id"]
    assert second["items"][0]["source"]["kind"] == "user"
    assert (
        client.get("/api/agents/" + next_role["id"] + "/history/" + newest["id"]).status_code == 404
    )
    assert (
        client.get("/api/agents/" + owner["id"] + "/history?task=MAC-999999").json()["items"] == []
    )
    assert delete_task(client, item).status_code == 200
    history = client.get(
        "/api/agents/" + owner["id"] + "/history", params={"task": item["task_code"]}
    ).json()
    assert all(r["task_deleted"] for r in history["items"])
    expanded = client.get("/api/agents/" + owner["id"] + "/history/" + newest["id"]).json()
    assert expanded["artifact_id"] and len(expanded["attempts"]) == 1
    assert "messages" not in str(expanded["attempts"])


@pytest.mark.asyncio
async def test_global_activity_reflects_concurrent_calls_across_tasks(
    client, database, settings, monkeypatch
):
    entered, release = [], asyncio.Event()

    async def complete(self, request):
        entered.append(request["actor_name"])
        await release.wait()
        return ModelResult("完成", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "跨任务角色")
    first, second = task(client, owner), task(client, owner)
    stage(client, first, "running")
    stage(client, second, "running")
    worker = Worker(database, settings)
    await tick_until(worker, lambda: len(entered) == 2)
    activity = detail(client, first)["participants"][0]["active_tasks"]
    assert {item["task_code"] for item in activity} == {first["task_code"], second["task_code"]}
    release.set()
    await tick_until(
        worker,
        lambda: all(
            e["status"] == "succeeded"
            for e in [
                detail(client, first)["executions"][0],
                detail(client, second)["executions"][0],
            ]
        ),
    )
    assert detail(client, first)["participants"][0]["active_tasks"] == []


@pytest.mark.asyncio
async def test_retry_stays_in_one_invocation_with_frozen_name_and_version(
    client, database, settings, monkeypatch
):
    from tests.test_task_recovery import action
    from workbench.errors import DomainError

    fail = True

    async def complete(self, request):
        if fail:
            raise DomainError("test_failure", "首次失败")
        return ModelResult("重试成功", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "原始历史名称")
    item = task(client, owner)
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    endpoint = "/api/agents/" + owner["id"] + "/history"
    first = client.get(endpoint).json()["items"][0]
    changed = client.post(
        "/api/agents/" + owner["id"] + "/versions",
        json={"name": "改名后的角色", "expected_revision": 1, "config": owner["config"]},
    )
    assert changed.status_code == 201
    fail = False
    assert action(client, eid, "retry").status_code == 200
    await finish(database, settings, [eid])
    records = client.get(endpoint).json()["items"]
    assert len(records) == 1 and records[0]["id"] == first["id"]
    assert records[0]["started_at"] == first["started_at"]
    assert records[0]["agent_name"] == "原始历史名称" and records[0]["agent_version"] == 1
    assert records[0]["status"] == "succeeded" and records[0]["call_count"] == 2
    record = client.get(endpoint + "/" + first["id"]).json()
    assert [a["agent_version"] for a in record["attempts"]] == [1, 2]
    assert (
        client.get(endpoint, params={"after": records[0]["started_at"] + 1}).json()["items"] == []
    )
    assert len(client.get(endpoint, params={"status": "succeeded"}).json()["items"]) == 1
    assert client.get(endpoint, params={"cursor": "invalid"}).status_code == 400
