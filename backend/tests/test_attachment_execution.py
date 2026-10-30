"""A parsed upload grants only the explicitly frozen execution input."""

import asyncio

from sqlalchemy import func, select

from tests.test_conversations import space
from workbench.attachments.jobs import AttachmentJobRunner
from workbench.conversations.models import ConversationExecution
from workbench.runtime.models import IssueRun


def upload(client, conversation, name="source.md", content=b"Budget: 250000.\nEvidence required."):
    response = client.post(
        f"/api/conversations/{conversation['id']}/attachments",
        files={"file": (name, content, "text/plain")},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def parsed(client, database, settings, summary):
    runner = AttachmentJobRunner(database, settings)
    try:
        for _ in range(200):
            await runner.tick()
            current = client.get(
                f"/api/attachments/{summary['id']}/versions/{summary['version']}"
            ).json()
            if current["status"] not in ("queued", "running", "pending"):
                assert current["status"] in ("ready", "partial"), current
                return current
            await asyncio.sleep(0.025)
        raise AssertionError("Text attachment parsing did not finish")
    finally:
        await runner.close()


def reference(summary):
    return {
        "attachment_id": summary["id"],
        "version_id": summary["version_id"],
        "representation_id": (summary.get("representation") or {}).get("id"),
        "selector": {},
        "include_images": False,
    }


def test_upload_does_not_start_business_and_freezes_ready_snapshot(client, database, settings):
    conversation = space(client, "workspace", ("A",))
    original = "预算25万元。\n必须取得书面许可。\n".encode()
    item = upload(client, conversation, content=original)
    assert (
        client.get(f"/api/attachments/{item['id']}/versions/{item['version']}/original").content
        == original
    )
    with database.transaction() as session:
        assert session.scalar(select(func.count()).select_from(IssueRun)) == 0
        assert session.scalar(select(func.count()).select_from(ConversationExecution)) == 0
    item = asyncio.run(parsed(client, database, settings, item))
    sent = client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={"content": "核对预算和条件", "attachment_refs": [reference(item)]},
        headers={"Idempotency-Key": "frozen-upload"},
    )
    assert sent.status_code == 202 and sent.json()["status"] == "draft", sent.text
    execution_id = sent.json()["id"]
    action = client.post(
        f"/api/attachment-jobs/{item['job']['id']}/actions",
        json={"action": "retry", "expected_revision": item["job"]["revision"]},
    )
    assert action.status_code == 200, action.text
    newer = asyncio.run(parsed(client, database, settings, item))
    assert newer["representation"]["id"] != item["representation"]["id"]
    current = client.get(f"/api/conversations/{conversation['id']}").json()
    started = client.post(
        f"/api/conversations/{conversation['id']}/stage",
        json={"stage": "running", "expected_revision": current["revision"]},
        headers={"Idempotency-Key": "activate-frozen"},
    )
    assert started.status_code == 200, started.text
    with database.transaction() as session:
        execution = session.get(ConversationExecution, execution_id)
        frozen = execution.inputs["attachment_refs"][0]
        assert frozen["representation_id"] == item["representation"]["id"]
        assert frozen["representation_id"] != newer["representation"]["id"]
        assert frozen["version"] == 1 and frozen["frozen"]
    detail = client.get(f"/api/conversations/{conversation['id']}").json()
    message = next(m for m in detail["messages"] if m["id"] == sent.json()["source_message_id"])
    assert message["attachment_refs"][0]["representation_id"] == item["representation"]["id"]
    assert not message["references"]


def test_pending_draft_is_not_resolved_to_later_parse_or_auto_started(client, database, settings):
    conversation = space(client, "workspace", ("A",))
    item = upload(client, conversation)
    sent = client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={"content": "等附件就绪再由我启动", "attachment_refs": [reference(item)]},
        headers={"Idempotency-Key": "pending-draft"},
    )
    assert sent.status_code == 202, sent.text
    asyncio.run(parsed(client, database, settings, item))
    current = client.get(f"/api/conversations/{conversation['id']}").json()
    assert current["stage"] == "prepare"
    blocked = client.post(
        f"/api/conversations/{conversation['id']}/stage",
        json={"stage": "running", "expected_revision": current["revision"]},
        headers={"Idempotency-Key": "pending-must-not-rebind"},
    )
    assert blocked.status_code in (409, 422), blocked.text
    with database.transaction() as session:
        assert (
            session.get(ConversationExecution, sent.json()["id"]).inputs["attachment_refs"][0][
                "representation_id"
            ]
            is None
        )
        assert session.scalar(select(func.count()).select_from(IssueRun)) == 0


def test_attachment_identity_does_not_authorize_other_private_chat(client, database, settings):
    source = space(client, "private", ("A",))
    other = space(client, "private", ("B",))
    item = asyncio.run(parsed(client, database, settings, upload(client, source)))
    response = client.post(
        f"/api/conversations/{other['id']}/messages",
        json={"content": "读取别处材料", "attachment_refs": [reference(item)]},
        headers={"Idempotency-Key": "cross-chat"},
    )
    assert response.status_code == 403, response.text
    assert not client.get(f"/api/conversations/{other['id']}").json()["messages"]
