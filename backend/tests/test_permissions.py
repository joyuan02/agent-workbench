import asyncio

import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests, resume_task, send
from workbench.permissions.models import ToolOperation
from workbench.runtime.models import AgentRun, IssueRun
from workbench.runtime.providers import ModelResult
from workbench.worker import Worker


def agent(client, name="Designer"):
    response = client.post(
        "/api/agents", json={"name": name, "config": {"instructions": "Design useful agents."}}
    )
    assert response.status_code == 201, response.text
    return response.json()


def policy(client, subject, mode="allow", target_ids=None, skills=None, **overrides):
    current = client.get("/api/permissions/agents/" + subject["id"]).json()
    actions = (
        "agents.read",
        "agents.create",
        "agents.update",
        "agents.bind_skills",
        "agents.model",
        "agents.publish",
        "skills.read",
    )
    config = {
        "rules": {
            a: {
                "mode": "allow" if a in {"agents.read", "skills.read"} else mode,
                "scope": "created"
                if a in {"agents.bind_skills", "agents.model"} and not target_ids
                else "selected",
                "agent_ids": target_ids or [],
            }
            for a in actions
        },
        "skill_ids": skills or [],
        **overrides,
    }
    response = client.put(
        "/api/permissions/agents/" + subject["id"],
        json={"expected_revision": current["revision"], "config": config},
    )
    assert response.status_code == 200, response.text
    return response.json()


def space(client, subject, kind="workspace", title="Design room"):
    response = client.post(
        "/api/conversations",
        json={
            "kind": kind,
            "title": title,
            "members": [{"agent_version_id": subject["version_id"], "alias": "D"}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def change(name="New expert", **kwargs):
    return {
        "reason": "用户要求设计角色",
        "changes": [
            {
                "kind": "create",
                "name": name,
                "instructions": "Check evidence and uncertainty.",
                **kwargs,
            }
        ],
    }


def tool_model(monkeypatch, arguments, name="workbench_change_agents"):
    async def complete(self, request):
        if any(m.get("role") == "tool" for m in request["messages"]):
            return ModelResult("已处理平台工具结果。", {}, "test")
        call = {"id": "call-test", "name": name, "arguments": arguments}
        continuation = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": name, "arguments": __import__("json").dumps(arguments)},
                }
            ],
        }
        return ModelResult("", {}, "test", (call,), (continuation,))

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)


async def paused(database, settings, execution_id):
    worker = Worker(database, settings)
    try:
        for _ in range(200):
            await worker.tick()
            with database.transaction() as db:
                from workbench.conversations.models import ConversationExecution

                execution = db.get(ConversationExecution, execution_id)
                run = (
                    db.scalar(
                        select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id)
                    )
                    if execution.workflow_id
                    else None
                )
                ready = bool(run and run.status == "paused")
            if ready:
                await worker.tick()
                return
            await asyncio.sleep(0.01)
        raise AssertionError("Task did not pause for approval")
    finally:
        await asyncio.gather(*worker.tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_direct_creation_and_tool_transcript_are_durable(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    skill = client.get("/api/skills").json()[0]
    policy(client, designer, skills=[skill["id"]])
    tool_model(monkeypatch, change(skill_version_ids=[skill["id"]]))
    room = space(client, designer)
    execution = send(client, room, "@D 创建专家", key="create")
    await finish(database, settings, [execution["id"]])
    created = [a for a in client.get("/api/agents").json() if a["name"] == "New expert"]
    assert len(created) == 1
    assert created[0]["config"]["skill_version_ids"] == [skill["id"]]
    assert client.get("/api/permissions/agents/" + created[0]["id"]).json()["revision"] == 0
    ops = client.get("/api/permissions/operations").json()
    assert ops[0]["status"] == "applied"
    assert any(m.get("role") == "tool" for m in requests(database, execution["id"])[-1]["messages"])
    await finish(database, settings, [execution["id"]])
    assert len([a for a in client.get("/api/agents").json() if a["name"] == "New expert"]) == 1


@pytest.mark.asyncio
async def test_default_deny_unknown_tools_and_no_privilege_inheritance(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    room = space(client, designer)
    tool_model(monkeypatch, change("Forbidden"))
    execution = send(client, room, "@D 创建", key="denied")
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Forbidden" for a in client.get("/api/agents").json())
    assert client.get("/api/permissions/operations").json()[0]["status"] == "denied"
    calls = requests(database, execution["id"])
    assert {t["name"] for t in calls[0]["tools"]} <= {"workbench_read_context"}


@pytest.mark.asyncio
async def test_approval_exact_digest_resume_and_repeat_are_safe(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    policy(client, designer, "ask")
    tool_model(monkeypatch, change("Approved expert"))
    execution = send(client, space(client, designer), "@D 创建设计", key="approval")
    await paused(database, settings, execution["id"])
    operation = client.get("/api/permissions/operations?pending=true").json()[0]
    assert operation["plan"]["changes"][0]["after"]["name"] == "Approved expert"
    assert not any(a["name"] == "Approved expert" for a in client.get("/api/agents").json())
    url = "/api/permissions/operations/" + operation["id"] + "/decision"
    assert (
        client.post(url, json={"decision": "approve", "expected_digest": "0" * 64}).status_code
        == 409
    )
    response = client.post(
        url, json={"decision": "approve", "expected_digest": operation["digest"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied"
    assert (
        client.post(
            url, json={"decision": "approve", "expected_digest": operation["digest"]}
        ).json()["status"]
        == "applied"
    )
    resume_task(client, execution)
    await finish(database, settings, [execution["id"]])
    assert len([a for a in client.get("/api/agents").json() if a["name"] == "Approved expert"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["reject", "revoke", "cancel", "expire"])
async def test_pending_rejection_revocation_cancellation_and_expiry(
    client, database, settings, monkeypatch, action
):
    designer = agent(client)
    policy(client, designer, "ask")
    tool_model(monkeypatch, change("Must not exist"))
    execution = send(client, space(client, designer), "@D 创建", key="pending")
    await paused(database, settings, execution["id"])
    operation = client.get("/api/permissions/operations?pending=true").json()[0]
    if action == "reject":
        client.post(
            "/api/permissions/operations/" + operation["id"] + "/decision",
            json={"decision": "reject", "expected_digest": operation["digest"]},
        )
    elif action == "revoke":
        policy(client, designer, "deny")
    elif action == "cancel":
        client.post(
            "/api/conversation-executions/" + execution["id"] + "/actions",
            json={"action": "cancel"},
        )
    else:
        with database.transaction() as db:
            db.get(ToolOperation, operation["id"]).expires_at = 1
    resume_task(client, execution)
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Must not exist" for a in client.get("/api/agents").json())


@pytest.mark.asyncio
async def test_scope_skills_protected_targets_and_atomic_batch(
    client, database, settings, monkeypatch
):
    designer, target, outside = agent(client), agent(client, "Target"), agent(client, "Outside")
    policy(client, designer, target_ids=[target["id"]])
    arguments = {
        "reason": "Update two",
        "changes": [
            {
                "kind": "update",
                "agent_id": a["id"],
                "expected_revision": 1,
                "instructions": "CHANGED",
            }
            for a in (target, outside)
        ],
    }
    tool_model(monkeypatch, arguments)
    execution = send(client, space(client, designer), "@D 修改", key="scope")
    await finish(database, settings, [execution["id"]])
    assert (
        next(a for a in client.get("/api/agents").json() if a["id"] == target["id"])["revision"]
        == 1
    )
    skill = client.get("/api/skills").json()[0]
    tool_model(monkeypatch, change("Forbidden skill", skill_version_ids=[skill["id"]]))
    execution = send(client, space(client, designer), "@D 创建", key="skill")
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Forbidden skill" for a in client.get("/api/agents").json())
    policy(client, target)  # A target with management authority is protected.
    tool_model(
        monkeypatch,
        {
            "reason": "Modify",
            "changes": [
                {
                    "kind": "update",
                    "agent_id": target["id"],
                    "expected_revision": 1,
                    "instructions": "UNSAFE",
                }
            ],
        },
    )
    execution = send(client, space(client, designer), "@D 修改", key="protected")
    await finish(database, settings, [execution["id"]])
    assert client.get("/api/permissions/operations").json()[0]["status"] == "denied"


@pytest.mark.asyncio
async def test_permissions_granted_after_submission_do_not_expand_task(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    tool_model(monkeypatch, change("Late grant"))
    execution = send(client, space(client, designer), "@D 创建", key="frozen")
    policy(client, designer)
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Late grant" for a in client.get("/api/agents").json())


@pytest.mark.asyncio
async def test_library_updates_members_but_never_submitted_snapshots(client, database, settings):
    role = agent(client, "Follower")
    room, private = space(client, role), space(client, role, "private")
    before = send(client, room, "@D Original", key="before")
    changed = client.post(
        "/api/agents/" + role["id"] + "/versions",
        json={
            "name": "Renamed",
            "expected_revision": 1,
            "config": {"instructions": "NEW-INSTRUCTIONS", "sop": ["NEW-SOP"]},
        },
    )
    assert changed.status_code == 201, changed.text
    for value in (room, private):
        member = client.get("/api/conversations/" + value["id"]).json()["members"][0]
        assert member["version"] == 2 and member["alias"] == "D"
        assert member["agent_name"] == "Renamed"
    after = send(client, private, "@D New", key="after")
    await finish(database, settings, [before["id"], after["id"]])
    assert "NEW-INSTRUCTIONS" not in requests(database, before["id"])[0]["messages"][0]["content"]
    assert "NEW-INSTRUCTIONS" in requests(database, after["id"])[0]["messages"][0]["content"]
    with database.transaction() as db:
        assert len(list(db.scalars(select(AgentRun)))) >= 2


@pytest.mark.asyncio
async def test_next_task_grant_is_consumed_once_without_affecting_duplicates(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    policy(client, designer, execution_id="next")
    room = space(client, designer)
    tool_model(monkeypatch, change("Only once"))
    first = send(client, room, "@D 创建", key="one-time")
    assert send(client, room, "@D 创建", key="one-time")["id"] == first["id"]
    await finish(database, settings, [first["id"]])
    second = send(client, room, "@D 再次创建", key="one-time-second")
    await finish(database, settings, [second["id"]])
    assert len([a for a in client.get("/api/agents").json() if a["name"] == "Only once"]) == 1
    assert (
        client.get("/api/permissions/agents/" + designer["id"]).json()["config"]["execution_id"]
        == first["id"]
    )
    assert client.get("/api/permissions/operations").json()[0]["status"] == "denied"


@pytest.mark.asyncio
async def test_change_quota_and_disallowed_fields_cannot_be_bypassed(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    policy(client, designer, max_changes_per_task=1)
    args = {
        "reason": "two changes",
        "changes": [change("One")["changes"][0], change("Two")["changes"][0]],
    }
    tool_model(monkeypatch, args)
    execution = send(client, space(client, designer), "@D 创建", key="quota")
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] in {"One", "Two"} for a in client.get("/api/agents").json())
    tool_model(monkeypatch, change("Forged", permissions={"admin": True}))
    execution = send(client, space(client, designer), "@D 创建", key="forged")
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Forged" for a in client.get("/api/agents").json())
    assert client.get("/api/permissions/operations").json()[0]["result"]["code"] == "tool_arguments"


@pytest.mark.asyncio
async def test_confirmation_rejects_stale_base_version_and_batch_stays_atomic(
    client, database, settings, monkeypatch
):
    designer, target = agent(client), agent(client, "Target")
    policy(client, designer, "ask", target_ids=[target["id"]])
    batch = {
        "reason": "create and update",
        "changes": [
            change("Should roll back")["changes"][0],
            {
                "kind": "update",
                "agent_id": target["id"],
                "expected_revision": 1,
                "instructions": "PROPOSED",
            },
        ],
    }
    tool_model(monkeypatch, batch)
    execution = send(client, space(client, designer), "@D 更新", key="stale")
    await paused(database, settings, execution["id"])
    operation = client.get("/api/permissions/operations?pending=true").json()[0]
    client.post(
        "/api/agents/" + target["id"] + "/versions",
        json={"name": "Target", "expected_revision": 1, "config": {"instructions": "OWNER-CHANGE"}},
    )
    response = client.post(
        "/api/permissions/operations/" + operation["id"] + "/decision",
        json={"decision": "approve", "expected_digest": operation["digest"]},
    )
    assert response.json()["status"] == "failed"
    assert not any(a["name"] == "Should roll back" for a in client.get("/api/agents").json())
    resume_task(client, execution)
    await finish(database, settings, [execution["id"]])


@pytest.mark.asyncio
async def test_read_scope_never_exposes_private_history_or_disallowed_agents(
    client, database, settings, monkeypatch
):
    designer, target, hidden = agent(client), agent(client, "Visible"), agent(client, "Hidden")
    private = space(client, target, "private", "PRIVATE-NAME")
    send(client, private, "PRIVATE-SECRET", key="note", execute=False)
    policy(client, designer, target_ids=[target["id"]])
    tool_model(monkeypatch, {}, "workbench_list_agents")
    execution = send(client, space(client, designer), "@D 查看角色", key="read")
    await finish(database, settings, [execution["id"]])
    context = str(requests(database, execution["id"])[-1]["messages"])
    assert target["id"] in context
    assert hidden["id"] not in context
    assert "PRIVATE-SECRET" not in context and "PRIVATE-NAME" not in context


@pytest.mark.asyncio
async def test_self_modification_is_denied_even_with_broad_scope(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    policy(
        client,
        designer,
        rules={
            "agents.update": {"mode": "allow", "scope": "all", "allow_protected": True},
            "agents.publish": {"mode": "allow", "scope": "all", "allow_protected": True},
        },
    )
    tool_model(
        monkeypatch,
        {
            "reason": "Self edit",
            "changes": [
                {
                    "kind": "update",
                    "agent_id": designer["id"],
                    "expected_revision": 1,
                    "instructions": "NEW-SELF",
                }
            ],
        },
    )
    execution = send(client, space(client, designer), "@D 修改", key="self")
    await finish(database, settings, [execution["id"]])
    assert (
        next(a for a in client.get("/api/agents").json() if a["id"] == designer["id"])["revision"]
        == 1
    )


@pytest.mark.asyncio
async def test_created_scope_includes_only_verified_creator_records(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    policy(client, designer)
    tool_model(monkeypatch, change("Created target"))
    execution = send(client, space(client, designer), "@D 创建", key="created-scope")
    await finish(database, settings, [execution["id"]])
    created = next(a for a in client.get("/api/agents").json() if a["name"] == "Created target")
    settings_policy = client.get("/api/permissions/agents/" + designer["id"]).json()
    for action in ("agents.update", "agents.publish"):
        settings_policy["config"]["rules"][action]["scope"] = "created"
    response = client.put(
        "/api/permissions/agents/" + designer["id"],
        json={
            "expected_revision": settings_policy["revision"],
            "config": settings_policy["config"],
        },
    )
    assert response.status_code == 200
    tool_model(
        monkeypatch,
        {
            "reason": "Improve own creation",
            "changes": [
                {
                    "kind": "update",
                    "agent_id": created["id"],
                    "expected_revision": 1,
                    "sop": ["Verify evidence"],
                }
            ],
        },
    )
    execution = send(client, space(client, designer), "@D 完善", key="created-update")
    await finish(database, settings, [execution["id"]])
    assert (
        next(a for a in client.get("/api/agents").json() if a["id"] == created["id"])["revision"]
        == 2
    )


def test_policy_revisions_validation_and_owner_auth(client, settings, database):
    designer = agent(client)
    configured = policy(client, designer)
    assert (
        client.put(
            "/api/permissions/agents/" + designer["id"], json={"expected_revision": 0, "config": {}}
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/api/permissions/agents/" + designer["id"],
            json={
                "expected_revision": configured["revision"],
                "config": {"rules": {"admin": {"mode": "allow"}}},
            },
        ).status_code
        == 422
    )
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from workbench.main import create_app

    settings.api_token = SecretStr("owner-token")
    with TestClient(create_app(settings, database)) as secured:
        assert (
            secured.put(
                "/api/permissions/agents/" + designer["id"],
                json={"expected_revision": 1, "config": {}},
            ).status_code
            == 401
        )
        assert secured.get("/api/permissions/audit").status_code == 401
