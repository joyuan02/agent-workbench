"""Saved navigation receipts follow their published reply, not the latest step body."""

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from tests.test_platform_navigation import listed, nav, resolve, run_calls
from workbench.capabilities.models import CapabilityOperation
from workbench.errors import DomainError
from workbench.runtime.delivery_models import DeliveryDraft
from workbench.runtime.models import Artifact, IssueRun, StepAttempt
from workbench.runtime.providers import DemoProvider, ModelResult


def replies(client, source):
    detail = client.get("/api/conversations/" + source["id"]).json()
    return [message for message in detail["messages"] if message["role"] == "assistant"]


@pytest.mark.asyncio
async def test_tool_rounds_bind_navigation_receipts_to_the_committed_reply(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["platform_navigate", "calculate"])
    _agent, source, run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        [
            nav({"kind": "page", "page": "workspace"}),
            ("cap_calculate", {"expression": "6 * 7"}, "applied"),
            nav({"kind": "page", "page": "skills"}),
        ],
        agent=agent,
    )
    reply = replies(client, source)[0]
    navigation = [
        operation for operation in operations if operation["capability_id"] == "platform_navigate"
    ]
    assert len(navigation) == 2
    assert all(operation["message_id"] == reply["id"] for operation in navigation)
    assert all(operation["attempt_id"] for operation in navigation)
    assert all(operation["navigation_status"] == "ready" for operation in navigation)
    assert all(operation["navigation_reason"] is None for operation in navigation)
    assert set(reply["delivery"]["validation"]["navigation_operation_ids"]) == {
        operation["id"] for operation in navigation
    }
    calculator = next(
        operation for operation in operations if operation["capability_id"] == "calculate"
    )
    assert calculator["message_id"] is None
    assert calculator["navigation_status"] is None
    assert calculator["navigation_reason"] is None
    with database.transaction() as session:
        used = session.get(IssueRun, run_id).used_calls
    assert listed(client, run_id) == operations
    assert all(resolve(client, operation).status_code == 200 for operation in navigation)
    with database.transaction() as session:
        assert session.get(IssueRun, run_id).used_calls == used


@pytest.mark.asyncio
async def test_legacy_reply_binding_requires_the_verified_frozen_source(
    client, database, settings, monkeypatch
):
    _agent, source, run_id, operations = await run_calls(
        client, database, settings, monkeypatch, [nav({"kind": "page", "page": "workspace"})]
    )
    reply = replies(client, source)[0]
    operation = operations[0]
    with database.transaction() as session:
        artifact = session.get(Artifact, reply["artifact_id"])
        validation = dict(artifact.validation)
        del validation["navigation_operation_ids"]
        validation.pop("publication_attempt_id", None)
        artifact.validation = validation
        source_attempt = session.get(StepAttempt, validation["source_attempt_id"])
        source_request = dict(source_attempt.request)
        assert source_request["context_sources"]["capability:" + operation["id"]]
    assert listed(client, run_id)[0]["message_id"] == reply["id"]
    with database.transaction() as session:
        attempt = session.get(StepAttempt, validation["source_attempt_id"])
        request = dict(source_request)
        sources = dict(request["context_sources"])
        key = "capability:" + operation["id"]
        sources[key] = {**sources[key], "hash": "wrong-hash"}
        attempt.request = {**request, "context_sources": sources}
    fallback = listed(client, run_id)[0]
    assert fallback["message_id"] is None
    assert fallback["navigation_status"] == "ready"
    assert len(fallback["navigation_cards"]) == 1
    with database.transaction() as session:
        session.get(Artifact, reply["artifact_id"]).validation = []
    assert listed(client, run_id)[0]["message_id"] is None


@pytest.mark.asyncio
async def test_restored_version_does_not_repeat_navigation_as_a_new_operation(
    client, database, settings, monkeypatch
):
    _agent, source, run_id, operations = await run_calls(
        client, database, settings, monkeypatch, [nav({"kind": "page", "page": "workspace"})]
    )
    original = replies(client, source)[0]
    restored = client.post(
        f"/api/steps/{original['step_id']}/deliveries/restore",
        json={
            "attempt_id": original["delivery"]["validation"]["source_attempt_id"],
            "expected_artifact_id": original["artifact_id"],
        },
        headers={"Idempotency-Key": "restore-navigation-source"},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["version"] == 2
    assert restored.json()["validation"]["navigation_operation_ids"] == []
    messages = replies(client, source)
    assert len(messages) == 2
    assert listed(client, run_id)[0]["message_id"] == original["id"]
    assert resolve(client, operations[0]).status_code == 200
    # The same rule applies to old deliveries without the new persisted projection.
    with database.transaction() as session:
        for message in messages:
            artifact = session.get(Artifact, message["artifact_id"])
            artifact.validation = {
                key: value
                for key, value in artifact.validation.items()
                if key != "navigation_operation_ids"
            }
    assert listed(client, run_id)[0]["message_id"] == original["id"]


@pytest.mark.asyncio
async def test_retry_reuses_the_saved_navigation_receipt_without_claiming_a_failed_reply(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["platform_navigate"])
    source = private(client, agent)
    failing = True

    async def complete(_self, request):
        if not request.get("tool_receipts"):
            return call_result(
                "cap_platform_navigate", {"destination": {"kind": "page", "page": "workspace"}}
            )
        if failing:
            raise DomainError("test_provider_failure", "离线模拟中断", 502)
        return final("根据已保存的导航回执说明如何进入工作区。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, source).status_code == 202
    await pump(database, settings)
    detail = client.get("/api/conversations/" + source["id"]).json()
    execution = detail["executions"][0]
    assert execution["status"] == "failed"
    run_id = execution["run_id"]
    before = listed(client, run_id)
    assert len(before) == 1 and before[0]["message_id"] is None
    failing = False
    retried = client.post(
        f"/api/conversation-executions/{execution['id']}/actions",
        json={"action": "retry"},
        headers={"Idempotency-Key": "retry-navigation-source"},
    )
    assert retried.status_code == 200, retried.text
    await pump(database, settings)
    after = listed(client, run_id)
    assert len(after) == 1 and after[0]["id"] == before[0]["id"]
    assert after[0]["message_id"] == replies(client, source)[0]["id"]


@pytest.mark.asyncio
async def test_published_sources_cannot_bind_a_receipt_from_another_run(
    client, database, settings, monkeypatch
):
    _agent, first, first_run, first_operations = await run_calls(
        client, database, settings, monkeypatch, [nav({"kind": "page", "page": "workspace"})]
    )
    _agent, second, second_run, second_operations = await run_calls(
        client, database, settings, monkeypatch, [nav({"kind": "page", "page": "skills"})]
    )
    first_reply, second_reply = replies(client, first)[0], replies(client, second)[0]
    with database.transaction() as session:
        artifact = session.get(Artifact, first_reply["artifact_id"])
        artifact.validation = {
            **artifact.validation,
            "source_attempt_id": second_reply["delivery"]["validation"]["source_attempt_id"],
            "publication_attempt_id": second_reply["delivery"]["validation"][
                "publication_attempt_id"
            ],
            "navigation_operation_ids": [first_operations[0]["id"], second_operations[0]["id"]],
        }
    assert listed(client, first_run)[0]["message_id"] is None
    assert listed(client, second_run)[0]["message_id"] == second_reply["id"]


@pytest.mark.asyncio
async def test_publish_draft_keeps_body_source_and_binds_later_navigation_receipt(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["calculate", "platform_navigate"])
    source = private(client, agent)
    draft_body = final("这是已缓存的完整平台操作说明与验证边界。 ").content

    async def complete(_self, request):
        rounds = len(request.get("tool_receipts", []))
        if rounds == 0:
            tool = call_result("cap_calculate", {"expression": "6 * 7"}, "draft-calculation")
            return ModelResult(draft_body, {}, "demo", tool.tool_calls, tool.continuation)
        if rounds == 1:
            return call_result(
                "cap_platform_navigate",
                {"destination": {"kind": "page", "page": "workspace"}},
                "draft-navigation",
            )
        with database.transaction() as session:
            draft = session.scalar(select(DeliveryDraft).where(DeliveryDraft.state == "ready"))
            assert draft is not None
            return ModelResult("[[publish_draft:" + draft.id + "]]", {}, "demo")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, source).status_code == 202
    await pump(database, settings)
    detail = client.get("/api/conversations/" + source["id"]).json()
    assert detail["executions"][0]["status"] == "succeeded"
    reply = replies(client, source)[0]
    assert reply["content"] == draft_body
    validation = reply["delivery"]["validation"]
    assert validation["source_attempt_id"] != validation["publication_attempt_id"]
    operations = listed(client, detail["executions"][0]["run_id"])
    navigation = next(
        operation for operation in operations if operation["capability_id"] == "platform_navigate"
    )
    assert navigation["message_id"] == reply["id"]
    assert validation["navigation_operation_ids"] == [navigation["id"]]


@pytest.mark.asyncio
async def test_parallel_agents_bind_only_their_own_step_receipts(
    client, database, settings, monkeypatch
):
    agents = [
        role(client, name="导航成员" + str(index), capabilities=["platform_navigate"])
        for index in (1, 2)
    ]
    response = client.post(
        "/api/conversations",
        json={
            "title": "两名成员独立导航",
            "description": "各自说明工作区入口和操作边界。",
            "owner_agent_id": agents[0]["id"],
            "run_settings": {
                "steps": [
                    {
                        "key": "member-" + str(index),
                        "agent_id": agent["id"],
                        "instruction": "说明工作区入口和操作边界",
                        "context_policy": {"mode": "strict"},
                    }
                    for index, agent in enumerate(agents)
                ]
            },
        },
    )
    assert response.status_code == 201, response.text
    source = response.json()

    async def complete(_self, request):
        if not request.get("tool_receipts"):
            return call_result(
                "cap_platform_navigate", {"destination": {"kind": "page", "page": "workspace"}}
            )
        return final("入口已按本成员实际回执保存，导航仅定位。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    started = client.post(
        f"/api/conversations/{source['id']}/stage",
        json={"stage": "running", "expected_revision": source["revision"]},
        headers={"Idempotency-Key": "parallel-navigation"},
    )
    assert started.status_code == 200, started.text
    await pump(database, settings)
    detail = client.get("/api/conversations/" + source["id"]).json()
    run_id = detail["executions"][0]["run_id"]
    messages = replies(client, source)
    assert len(messages) == 2
    operations = listed(client, run_id)
    assert len(operations) == 2
    assert len({operation["message_id"] for operation in operations}) == 2
    for operation in operations:
        reply = next(message for message in messages if message["id"] == operation["message_id"])
        assert reply["step_id"] == operation["step_id"]
        assert reply["delivery"]["validation"]["navigation_operation_ids"] == [operation["id"]]


@pytest.mark.parametrize(
    "change", ["revoke", "disable", "invalid_arguments", "invalid_snapshot", "denied"]
)
@pytest.mark.asyncio
async def test_unavailable_navigation_has_only_a_safe_reason_code(
    client, database, settings, monkeypatch, change
):
    agent, _source, run_id, operations = await run_calls(
        client, database, settings, monkeypatch, [nav({"kind": "page", "page": "workspace"})]
    )
    if change == "revoke":
        grant(client, agent, [])
    elif change == "disable":
        capability = next(
            item
            for item in client.get("/api/capabilities").json()
            if item["id"] == "platform_navigate"
        )
        response = client.patch(
            "/api/capabilities/platform_navigate",
            json={"enabled": False, "expected_revision": capability["revision"]},
        )
        assert response.status_code == 200
    else:
        with database.transaction() as session:
            operation = session.get(CapabilityOperation, operations[0]["id"])
            if change == "invalid_arguments":
                operation.arguments = {
                    "destination": {"kind": "page", "page": "https://invalid.example"}
                }
            elif change == "invalid_snapshot":
                operation.snapshot = {}
            else:
                operation.status = "denied"
    projection = listed(client, run_id)[0]
    assert projection["navigation_cards"] == []
    if change == "denied":
        assert projection["message_id"] is None
        assert projection["navigation_status"] is None
        assert projection["navigation_reason"] is None
    else:
        assert projection["navigation_status"] == "unavailable"
        expected = {
            "invalid_arguments": "invalid_arguments",
            "invalid_snapshot": "navigation_unavailable",
        }.get(change, "authorization_changed")
        assert projection["navigation_reason"] == expected
    assert resolve(client, projection).status_code in (403, 404)
