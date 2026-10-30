import asyncio

import pytest

from tests.test_conversations import finish, requests, send, space
from tests.test_task_stages import detail, role, stage, task, tick_until
from workbench.runtime.providers import ModelResult
from workbench.worker import Worker


def forward(client, item, source, agent, step=None, key="note", body="仅有目标可读的审查意见"):
    return client.post(
        "/api/conversations/" + item["id"] + "/notes",
        json={
            "source_message_id": source["id"],
            "source_hash": source["source_hash"],
            "target_agent_id": agent,
            "target_step_id": step,
            "body": body,
        },
        headers={"Idempotency-Key": key},
    )


@pytest.mark.asyncio
async def test_explicit_note_has_receipt_without_scheduling_or_peer_leakage(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        return ModelResult("独立分析-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    ex = send(client, item, "@A 和 @B 并行分析，然后 @C 综合", context_mode="independent")
    worker = Worker(database, settings)
    await worker.tick()
    current = detail(client, item)
    target = current["executions"][0]["steps"][-1]
    target_agent = next(m["agent_id"] for m in current["members"] if m["id"] == target["member_id"])
    source = current["messages"][0]
    response = forward(client, item, source, target_agent, target["id"])
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "queued"
    assert (
        forward(client, item, source, target_agent, target["id"]).json()["id"]
        == response.json()["id"]
    )
    assert (
        forward(client, item, source, target_agent, target["id"], body="另一意见").status_code
        == 409
    )
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "succeeded")
    await asyncio.gather(*worker.tasks)
    recorded = requests(database, ex["id"])
    assert "仅有目标可读的审查意见" not in str(recorded[0])
    assert "仅有目标可读的审查意见" not in str(recorded[1])
    assert "仅有目标可读的审查意见" in str(recorded[2])
    note = client.get("/api/conversations/" + item["id"] + "/notes").json()[0]
    assert note["status"] == "delivered" and note["delivered_step_id"] == target["id"]
    assert (
        client.post(
            "/api/conversations/" + item["id"] + "/notes/" + note["id"] + "/cancel", json={}
        ).status_code
        == 409
    )
    assert len(detail(client, item)["executions"]) == 1


@pytest.mark.asyncio
async def test_running_inputs_do_not_change_and_future_note_waits_for_new_run(
    client, database, settings, monkeypatch
):
    owner = role(client, "输入冻结")
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def complete(self, request):
        calls.append(request)
        if len(calls) == 1:
            entered.set()
            await release.wait()
        return ModelResult("独立结论", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, owner)
    stage(client, item, "running")
    current = detail(client, item)
    ex = current["executions"][0]
    source = current["messages"][0]
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    ex = detail(client, item)["executions"][0]
    assert forward(client, item, source, owner["id"], ex["steps"][0]["id"]).status_code == 409
    response = forward(client, item, source, owner["id"], None, "future")
    assert response.status_code == 201
    release.set()
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "succeeded")
    await asyncio.gather(*worker.tasks)
    assert "仅有目标可读的审查意见" not in str(calls[0])
    assert client.get("/api/conversations/" + item["id"] + "/notes").json()[0]["status"] == "queued"
    ex2 = send(client, detail(client, item), "继续核对", key="next")
    await finish(database, settings, [ex2["id"]])
    assert "仅有目标可读的审查意见" in str(calls[-1])
    assert (
        client.get("/api/conversations/" + item["id"] + "/notes").json()[0]["status"] == "delivered"
    )


def test_forwarding_checks_source_version_conversation_and_blank_body(client):
    item = space(client)
    send(client, item, "待核对", execute=False)
    source = detail(client, item)["messages"][0]
    aid = item["members"][0]["agent_id"]
    bad = {**source, "source_hash": "0" * 64}
    assert forward(client, item, bad, aid).status_code == 409
    assert forward(client, item, source, aid, body="  ").status_code == 422
    other = space(client)
    assert forward(client, other, source, aid).status_code == 404


def test_queued_note_can_be_cancelled_without_starting_a_run(client):
    item = space(client)
    send(client, item, "只记录背景", execute=False)
    source = detail(client, item)["messages"][0]
    response = forward(client, item, source, item["members"][0]["agent_id"])
    assert response.status_code == 201
    url = "/api/conversations/" + item["id"] + "/notes/" + response.json()["id"] + "/cancel"
    assert client.post(url, json={}).json()["status"] == "cancelled"
    assert client.post(url, json={}).json()["status"] == "cancelled"
    assert len(detail(client, item)["executions"]) == 1
    assert detail(client, item)["executions"][0]["workflow_id"] is None
    assert detail(client, item)["executions"][0]["used_calls"] == 0
