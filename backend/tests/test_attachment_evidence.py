"""Reading state and exact citations are checked against real frozen CAS records."""

import base64
import json

import pytest
from sqlalchemy import select

from tests.test_attachments import document, publish, ref, room, upload
from tests.test_conversations import finish, send
from tests.test_framework import call_result, final
from workbench.attachments.citations import citation_href, covered, parse_anchor, prose
from workbench.attachments.models import AttachmentEvidence, AttachmentVersion
from workbench.attachments.observations import observe_input
from workbench.errors import DomainError
from workbench.runtime.models import Artifact
from workbench.runtime.providers import DemoProvider


def source(client, database, settings, count=30):
    conversation = room(client)
    uploaded = upload(client, conversation).json()
    texts = [f"位置 {i}：试验值 {1000 + i}。\n" for i in range(1, count + 1)]
    representation = publish(database, settings, document(*texts))
    return conversation, uploaded, representation, texts


def messages(client, conversation):
    return client.get("/api/conversations/" + conversation["id"]).json()["messages"]


@pytest.mark.asyncio
async def test_backread_citation_and_paged_coverage_preserve_exact_scope(
    client, database, settings, monkeypatch
):
    conversation, uploaded, representation, texts = source(client, database, settings)
    count = 0

    async def complete(_self, request):
        nonlocal count
        count += 1
        if count == 1:
            identity = next(
                s for s, v in request["context_sources"].items() if v.get("kind") == "attachment"
            )
            result = call_result(
                "workbench_read_context",
                {"source_id": identity, "selector": {"segment_ids": ["segment-25"]}},
            )
        else:
            result = json.loads(request["messages"][-1]["content"])
            href = result["segments"][0]["citation_href"]
            result = final("关键数字来自指定位置。" + f"[来源]({href})")
        return __import__("dataclasses").replace(result, diagnostics={"input_submitted": True})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(
        client, conversation, "核对后半部分的数字", attachment_refs=[ref(uploaded, representation)]
    )
    await finish(database, settings, [execution["id"]])
    items = messages(client, conversation)
    user, answer = items[0], items[-1]
    assert answer["attachment_citations"][0]["locator"] == {"page": 25}
    citation = answer["attachment_citations"][0]
    detail = client.get(f"/api/messages/{answer['id']}/attachment-citations/{citation['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["quote"] == texts[24]
    assert detail.json()["semantic_support"] == "not_verified"
    first = client.get(f"/api/messages/{user['id']}/attachment-evidence?limit=1").json()
    assert len(first["items"]) == 1 and first["next_cursor"]
    rows = first["items"]
    cursor = first["next_cursor"]
    while cursor:
        page = client.get(
            f"/api/messages/{user['id']}/attachment-evidence", params={"limit": 1, "cursor": cursor}
        ).json()
        rows.extend(page["items"])
        cursor = page["next_cursor"]
    assert len(rows) == 3 and len({r["id"] for r in rows}) == 3
    assert [r["state"] for r in rows].count("sent") == 2
    assert any(
        r["kind"] == "read" and r["payload"]["segments"][0]["locator"] == {"page": 25} for r in rows
    )
    coverage = client.get(
        f"/api/messages/{user['id']}/attachment-evidence/{rows[0]['id']}/coverage"
    ).json()
    assert coverage["totals"]["submitted_characters"] == sum(map(len, texts[:20])) + len(texts[24])
    assert coverage["totals"]["tool_read_characters"] == len(texts[24])
    assert (
        coverage["totals"]["not_confirmed_submitted_characters"]
        == sum(map(len, texts)) - coverage["totals"]["submitted_characters"]
    )
    assert (
        next(s for s in coverage["items"] if s["id"] == "segment-26")["submitted_characters"] == 0
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["unloaded", "foreign_version", "out_of_span"])
async def test_fabricated_citation_is_not_published_and_does_not_read_extra_text(
    client, database, settings, monkeypatch, kind
):
    conversation, uploaded, representation, _ = source(client, database, settings)
    calls = 0

    async def complete(_self, request):
        nonlocal calls
        calls += 1
        identity = next(
            s for s, v in request["context_sources"].items() if v.get("kind") == "attachment"
        )
        segment = "segment-26" if kind == "unloaded" else "segment-1"
        start, end = (1000, 1001) if kind == "out_of_span" else (0, 3)
        if kind == "foreign_version":
            identity = "attachment:11111111-1111-4111-8111-111111111111:" + representation
        return final("引用测试。" + f"[来源]({citation_href(identity, segment, start, end)})")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(
        client, conversation, "核对来源", attachment_refs=[ref(uploaded, representation)]
    )
    await finish(database, settings, [execution["id"]])
    detail = client.get("/api/conversations/" + conversation["id"]).json()
    assert detail["executions"][0]["status"] == "failed" and calls == 2
    assert not any(m["role"] == "assistant" for m in detail["messages"])
    with database.transaction() as db:
        assert db.scalar(select(Artifact)) is None
        assert not list(
            db.scalars(select(AttachmentEvidence).where(AttachmentEvidence.kind == "read"))
        )


@pytest.mark.asyncio
async def test_request_start_alone_does_not_confirm_input_submission(
    client, database, settings, monkeypatch
):
    conversation, uploaded, representation, _ = source(client, database, settings, 1)

    async def complete(_self, request):
        await request["_on_stream"]({"kind": "connecting", "request_sent": True, "elapsed": 0})
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(client, conversation, "核对", attachment_refs=[ref(uploaded, representation)])
    await finish(database, settings, [execution["id"]])
    user = messages(client, conversation)[0]
    rows = client.get(f"/api/messages/{user['id']}/attachment-evidence").json()["items"]
    assert rows[0]["state"] == "not_sent"  # The fake provider identifies itself as demo.
    with database.transaction() as db:
        observation = db.scalar(select(AttachmentEvidence))
        observe_input(
            db,
            observation.attempt_id,
            state="unknown",
            media=[
                {
                    "source_id": observation.source_id,
                    "asset_id": "synthetic",
                    "locator": {"page": 1},
                }
            ],
        )
    rows = client.get(f"/api/messages/{user['id']}/attachment-evidence").json()["items"]
    assert rows[0]["state"] == "unknown" and rows[0]["payload"]["images"]
    coverage = client.get(
        f"/api/messages/{user['id']}/attachment-evidence/{rows[0]['id']}/coverage"
    ).json()
    assert (
        coverage["totals"]["submitted_characters"] == 0
        and not coverage["items"][0]["image_submitted"]
    )


@pytest.mark.asyncio
async def test_confirmed_submission_survives_request_failure_and_cannot_be_downgraded(
    client, database, settings, monkeypatch
):
    conversation, uploaded, representation, _ = source(client, database, settings, 1)

    async def complete(_self, request):
        await request["_on_stream"]({"kind": "connecting", "input_submitted": True, "elapsed": 0})
        raise DomainError("provider_error", "自制响应失败")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(client, conversation, "核对", attachment_refs=[ref(uploaded, representation)])
    await finish(database, settings, [execution["id"]])
    with database.transaction() as db:
        observation = db.scalar(select(AttachmentEvidence))
        observe_input(db, observation.attempt_id, state="not_sent")
    user = messages(client, conversation)[0]
    rows = client.get(f"/api/messages/{user['id']}/attachment-evidence").json()["items"]
    assert rows[0]["state"] == "sent" and rows[0]["step"]["attempt_status"] == "failed"


@pytest.mark.asyncio
async def test_citation_keeps_frozen_representation_after_retry_and_hide(
    client, database, settings, monkeypatch
):
    conversation, uploaded, representation, texts = source(client, database, settings, 1)

    async def complete(_self, request):
        payload = json.loads(request["messages"][1]["content"])
        href = payload["attachments"][0]["segments"][0]["citation_href"]
        return final("原文定位。" + f"[来源]({href})")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(client, conversation, "核对", attachment_refs=[ref(uploaded, representation)])
    await finish(database, settings, [execution["id"]])
    answer = messages(client, conversation)[-1]
    original = client.get(
        f"/api/messages/{answer['id']}/attachment-citations/{answer['attachment_citations'][0]['id']}"
    ).json()
    with database.transaction() as db:
        # A later representation is a distinct immutable object, never a replacement.
        version = db.get(AttachmentVersion, uploaded["version_id"])
        old_current = version.current_representation_id
        assert old_current == representation
    current = client.get(f"/api/attachments/{uploaded['id']}/versions/1").json()
    removed = client.post(
        f"/api/attachments/{uploaded['id']}/removal",
        json={"action": "hide", "expected_revision": current["revision"]},
    )
    assert removed.status_code == 200, removed.text
    after = client.get(
        f"/api/messages/{answer['id']}/attachment-citations/{answer['attachment_citations'][0]['id']}"
    )
    assert after.status_code == 200 and after.json() == original
    assert original["quote"] == texts[0]


@pytest.mark.asyncio
async def test_observation_and_citation_ids_do_not_authorize_other_messages(
    client, database, settings, monkeypatch
):
    conversation, uploaded, representation, _ = source(client, database, settings, 1)

    async def complete(_self, request):
        href = json.loads(request["messages"][1]["content"])["attachments"][0]["segments"][0][
            "citation_href"
        ]
        return final("有来源。" + f"[来源]({href})")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(client, conversation, "核对", attachment_refs=[ref(uploaded, representation)])
    await finish(database, settings, [execution["id"]])
    user, answer = messages(client, conversation)[0], messages(client, conversation)[-1]
    row = client.get(f"/api/messages/{user['id']}/attachment-evidence").json()["items"][0]
    foreign = room(client)
    other = send(client, foreign, "独立消息")
    await finish(database, settings, [other["id"]])
    other_message = messages(client, foreign)[-1]
    assert (
        client.get(
            f"/api/messages/{other_message['id']}/attachment-evidence/{row['id']}/coverage"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/messages/{other_message['id']}/attachment-citations/{answer['attachment_citations'][0]['id']}"
        ).status_code
        == 404
    )
    cursor = base64.urlsafe_b64encode(
        json.dumps({"message_id": other_message["id"], "at": 0, "id": row["id"]}).encode()
    ).decode()
    assert (
        client.get(
            f"/api/messages/{user['id']}/attachment-evidence", params={"cursor": cursor}
        ).status_code
        == 422
    )


def test_character_intervals_require_no_gaps_and_code_examples_are_not_citations():
    assert covered(
        [{"id": "s", "start": 0, "end": 3}, {"id": "s", "start": 3, "end": 9}], "s", 2, 8
    )
    assert not covered(
        [{"id": "s", "start": 0, "end": 3}, {"id": "s", "start": 4, "end": 9}], "s", 2, 8
    )
    assert prose("```md\n[x](#attachment/invalid)\n```\n正文 `code`") == "正文 "
    with pytest.raises(ValueError):
        parse_anchor("#attachment/not-a-reference")


@pytest.mark.asyncio
async def test_a_task_without_attachments_cannot_publish_a_fabricated_precise_source(
    client, database, settings, monkeypatch
):
    conversation = room(client)

    async def complete(_self, request):
        href = citation_href(
            "attachment:11111111-1111-4111-8111-111111111111:22222222-2222-4222-8222-222222222222",
            "segment-1",
            0,
            2,
        )
        return final("无资料任务伪造引用。" + f"[来源]({href})")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(client, conversation, "无附件核对")
    await finish(database, settings, [execution["id"]])
    assert not any(m["role"] == "assistant" for m in messages(client, conversation))
    assert (
        client.get("/api/conversations/" + conversation["id"]).json()["executions"][0]["status"]
        == "failed"
    )
