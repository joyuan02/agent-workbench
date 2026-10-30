import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests, send, space
from tests.test_task_memory import edit_memory, memory
from workbench.conversations.models import Message
from workbench.runtime.models import RunStep, StepAttempt
from workbench.runtime.stream_models import StreamDraft


def updates(client, item, cursor=None):
    result = client.get(
        "/api/conversations/" + item["id"] + "/updates", params={"cursor": cursor} if cursor else {}
    )
    assert result.status_code == 200, result.text
    return result.json()


@pytest.mark.asyncio
async def test_incremental_sequence_emoji_reconnect_and_no_new_call(client, database, settings):
    item = space(client, names=("A",))
    execution = send(client, item, "@A 完成")
    await finish(database, settings, [execution["id"]])
    first = updates(client, item)
    assert first["snapshot"]
    second = updates(client, item, first["cursor"])
    assert second["snapshot"] is None and not second["drafts"]
    with database.transaction() as db:
        step = db.scalar(select(RunStep))
        attempt = db.scalar(select(StepAttempt).where(StepAttempt.step_id == step.id))
        step.status = "failed"
        draft = db.get(StreamDraft, attempt.id)
        draft.content = "正文🙂"
        draft.state = "incomplete"
        draft.sequence += 1
    third = updates(client, item, second["cursor"])
    patch = third["drafts"][0]
    assert patch["mode"] == "replace" and patch["content"] == "正文🙂"
    with database.transaction() as db:
        draft = db.get(StreamDraft, patch["attempt_id"])
        draft.content += "继续"
        draft.sequence += 1
    fourth = updates(client, item, third["cursor"])
    assert fourth["snapshot"] is None
    assert fourth["drafts"][0]["content"] == "继续" and fourth["drafts"][0]["offset_utf16"] == 4
    replay = updates(client, item, "broken-cursor")
    assert (
        replay["drafts"][0]["mode"] == "replace" and replay["drafts"][0]["content"] == "正文🙂继续"
    )
    assert len(requests(database, execution["id"])) == 1


@pytest.mark.asyncio
async def test_requirement_older_than_80_turns_and_64_manual_entries_survive(
    client, database, settings
):
    item = space(client, names=("A",))
    value = memory(client, item)
    entries = [{"id": str(i), "text": "用户决策" + str(i), "kind": "decision"} for i in range(64)]
    response = client.put(
        "/api/conversations/" + item["id"] + "/memory",
        json={
            "expected_revision": value["revision"],
            "expected_epoch": value["epoch"],
            "entries": entries,
        },
    )
    assert response.status_code == 200
    with database.transaction() as db:
        db.add(
            Message(
                conversation_id=item["id"],
                role="user",
                author_name="我",
                content="关键前提：只有书面许可后才能启动。",
            )
        )
        for i in range(100):
            db.add(
                Message(
                    conversation_id=item["id"],
                    role="assistant",
                    author_name="旧讨论",
                    content="历史意见" + str(i),
                )
            )
    execution = send(client, item, "@A 继续分析")
    await finish(database, settings, [execution["id"]])
    request = requests(database, execution["id"])[0]
    assert "只有书面许可" in request["messages"][1]["content"]
    current = memory(client, item)
    assert len(current["document"]["entries"]) == 64
    assert any("只有书面许可" in r["text"] for r in current["document"]["requirements"])


@pytest.mark.asyncio
async def test_adoption_supersedes_sources_restore_and_epoch_fence(client, database, settings):
    item = space(client, names=("A",))
    execution = send(client, item, "@A 完成")
    await finish(database, settings, [execution["id"]])
    message = next(
        m
        for m in client.get("/api/conversations/" + item["id"]).json()["messages"]
        if m["role"] == "assistant"
    )
    old = edit_memory(client, item, "旧策略")
    adopted = client.post(
        "/api/conversations/" + item["id"] + "/memory/entries/adopt",
        json={
            "expected_revision": old["revision"],
            "expected_epoch": old["epoch"],
            "message_id": message["id"],
            "supersedes": "decision-1",
        },
    )
    assert adopted.status_code == 200, adopted.text
    current = adopted.json()
    entries = current["document"]["entries"]
    assert entries[0]["status"] == "superseded" and entries[1]["sources"]
    assert entries[1]["status"] == "unverified" and entries[1]["scope"] == "task"
    restored = client.post(
        "/api/conversations/"
        + item["id"]
        + "/memory/revisions/"
        + str(old["revision"])
        + "/restore",
        json={"expected_revision": current["revision"], "expected_epoch": current["epoch"]},
    )
    assert restored.status_code == 200
    value = restored.json()
    assert value["document"]["entries"][0]["text"] == "旧策略"
    client.post(
        "/api/conversations/" + item["id"] + "/memory/forget",
        json={"expected_revision": value["revision"], "expected_epoch": value["epoch"]},
    )
    assert (
        client.get(
            "/api/conversations/" + item["id"] + "/memory/revisions/" + str(old["revision"])
        ).status_code
        == 404
    )
