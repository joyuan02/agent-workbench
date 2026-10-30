import json

import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests, send, space
from tests.test_task_stages import role, task
from workbench.conversations.models import Conversation, Message
from workbench.memory.models import MemoryRevision, TaskMemory
from workbench.memory.service import (
    freeze_memory,
    record_finish,
    search,
)
from workbench.runtime.models import IssueRun


def memory(client, item):
    response = client.get("/api/conversations/" + item["id"] + "/memory")
    assert response.status_code == 200, response.text
    return response.json()


def edit_memory(client, item, text, **extra):
    value = memory(client, item)
    entries = [{"id": "decision-1", "text": text, "kind": "decision", "status": "valid", **extra}]
    response = client.put(
        "/api/conversations/" + item["id"] + "/memory",
        json={
            "expected_revision": value["revision"],
            "expected_epoch": value["epoch"],
            "entries": entries,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_memory_is_frozen_for_parallel_branches_and_other_task_private_cannot_see_it(
    client, database, settings
):
    item = space(client)
    edit_memory(client, item, "预算25万元，禁止投广告。保留反对意见，模拟尚未验证")
    execution = send(client, item, "@A 和 @B 并行分析，然后 @C 综合")
    edit_memory(client, item, "新的要求：预算30万元")
    await finish(database, settings, [execution["id"]])
    frozen = requests(database, execution["id"])
    assert len(frozen) == 3
    for request in frozen:
        user = request["messages"][1]["content"]
        assert "预算25万元" in user and "预算30万元" not in user
        assert request["memory_snapshot"]["authority"] == "data-only"
    other = space(client, names=("D",))
    other_execution = send(client, other, "@D 独立完成")
    await finish(database, settings, [other_execution["id"]])
    assert "预算25万元" not in json.dumps(
        requests(database, other_execution["id"]), ensure_ascii=False
    )
    private = space(client, kind="private", names=("P",))
    assert client.get("/api/conversations/" + private["id"] + "/memory").status_code == 422


def test_expiry_clears_only_derived_memory_indexes_and_does_not_rebuild_old_history(
    client, database, monkeypatch
):
    item = task(client, role(client, "记忆负责人"))
    value = edit_memory(client, item, "旧约束")
    with database.transaction() as db:
        state = db.get(TaskMemory, item["id"])
        expired_at = state.expires_at
        message = Message(
            conversation_id=item["id"], role="user", author_name="我", content="旧聊天保留"
        )
        db.add(message)
    monkeypatch.setattr("workbench.memory.service.now", lambda: expired_at + 1)
    cleared = memory(client, item)
    assert cleared["epoch"] == value["epoch"] + 1 and not cleared["document"]["entries"]
    assert cleared["source_count"] == 0
    with database.transaction() as db:
        assert list(db.scalars(select(Message).where(Message.conversation_id == item["id"])))
        assert all(
            not r.document or r.revision == cleared["revision"]
            for r in db.scalars(select(MemoryRevision))
        )
        frozen = freeze_memory(db, db.get(Conversation, item["id"]))
        assert frozen["history_floor"] == expired_at + 1
    viewed = memory(client, item)
    assert viewed["expires_at"] == cleared["expires_at"]
    assert viewed["revision"] == cleared["revision"]


@pytest.mark.asyncio
async def test_forget_fences_late_finish_and_preserves_historical_inputs(
    client, database, settings
):
    item = space(client, names=("A",))
    edit_memory(client, item, "原始策略S1")
    execution = send(client, item, "@A 完成任务")
    await finish(database, settings, [execution["id"]])
    frozen = requests(database, execution["id"])[0]
    value = memory(client, item)
    response = client.post(
        "/api/conversations/" + item["id"] + "/memory/forget",
        json={"expected_revision": value["revision"], "expected_epoch": value["epoch"]},
    )
    assert response.status_code == 200
    cleared = response.json()
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.conversation_id == item["id"]))
        record_finish(db, run)
    after = memory(client, item)
    assert after["revision"] == cleared["revision"] and after["source_count"] == 0
    assert requests(database, execution["id"])[0] == frozen


def test_stale_edits_and_cross_task_sources_are_rejected(client, database):
    first = task(client, role(client, "一"))
    second = task(client, role(client, "二"))
    old = memory(client, first)
    edit_memory(client, first, "新决策")
    response = client.put(
        "/api/conversations/" + first["id"] + "/memory",
        json={"expected_revision": old["revision"], "expected_epoch": old["epoch"], "entries": []},
    )
    assert response.status_code == 409
    assert not memory(client, second)["document"]["entries"]
    value = memory(client, first)
    response = client.put(
        "/api/conversations/" + first["id"] + "/memory",
        json={
            "expected_revision": value["revision"],
            "expected_epoch": value["epoch"],
            "entries": [
                {"id": "x", "kind": "decision", "text": "坏来源", "sources": ["other-task-source"]}
            ],
        },
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_branch_opinions_are_searchable_by_owner_but_not_auto_shared(
    client, database, settings
):
    item = space(client, names=("A",))
    execution = send(client, item, "@A 完成")
    await finish(database, settings, [execution["id"]])
    with database.transaction() as db:
        conversation = db.get(Conversation, item["id"])
        assert search(db, conversation, "", owner=True)
        assert all(s["scope"] == "task" for s in search(db, conversation, ""))
        snapshot = freeze_memory(db, conversation)
        assert not snapshot["sources"] or all(s["kind"] != "artifact" for s in snapshot["sources"])
    value = memory(client, item)
    assert all(
        p["kind"] == "agent_opinion" and p["status"] == "unverified"
        for p in value["document"]["artifacts"]
    )


@pytest.mark.asyncio
async def test_active_lease_protects_expiry_but_paused_task_can_expire(
    client, database, settings, monkeypatch
):
    from workbench.conversations.dispatch import dispatch_pending

    item = space(client, names=("A",))
    send(client, item, "@A 完成")
    with database.transaction() as db:
        dispatch_pending(db)
        run = db.scalar(select(IssueRun).where(IssueRun.conversation_id == item["id"]))
        state = db.get(TaskMemory, item["id"])
        boundary = state.expires_at + 1
        run.status = "running"
        run.lease_expires_at = boundary + 60
        original_epoch = state.epoch
    monkeypatch.setattr("workbench.memory.service.now", lambda: boundary)
    assert memory(client, item)["epoch"] == original_epoch
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.conversation_id == item["id"]))
        run.status = "paused"
    expired = memory(client, item)
    assert expired["epoch"] == original_epoch + 1 and not expired["document"]["entries"]
