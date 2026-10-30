"""Security regressions and recovery after an applied tool operation."""

import asyncio

import pytest
from sqlalchemy import select

from tests.test_channels import create_channel
from tests.test_conversations import finish, send
from tests.test_permissions import agent, change, policy, space, tool_model
from workbench.runtime.models import IssueRun, StepAttempt
from workbench.runtime.providers import DemoProvider
from workbench.worker import Worker


@pytest.mark.asyncio
async def test_selected_target_scope_cannot_assign_skills_to_new_roles(
    client, database, settings, monkeypatch
):
    designer, target = agent(client), agent(client, "Selected target")
    skill = client.get("/api/skills").json()[0]
    policy(client, designer, target_ids=[target["id"]], skills=[skill["id"]])
    tool_model(monkeypatch, change("Out of scope", skill_version_ids=[skill["id"]]))
    execution = send(client, space(client, designer), "@D 创建", key="new-target-scope")
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Out of scope" for a in client.get("/api/agents").json())
    assert client.get("/api/permissions/operations").json()[0]["status"] == "denied"


@pytest.mark.asyncio
async def test_model_assignment_requires_channel_allowlist(client, database, settings, monkeypatch):
    designer = agent(client)
    channel = create_channel(client)
    model = {"provider": "channel", "channel_id": channel["id"], "model": "qwen-test"}
    policy(client, designer)
    room = space(client, designer)
    tool_model(monkeypatch, change("Wrong channel", model=model))
    execution = send(client, room, "@D 创建", key="channel-denied")
    await finish(database, settings, [execution["id"]])
    assert not any(a["name"] == "Wrong channel" for a in client.get("/api/agents").json())
    policy(client, designer, channel_ids=[channel["id"]])
    tool_model(monkeypatch, change("Approved channel", model=model))
    execution = send(client, room, "@D 创建", key="channel-allowed")
    await finish(database, settings, [execution["id"]])
    created = next(a for a in client.get("/api/agents").json() if a["name"] == "Approved channel")
    assert created["config"]["model"]["channel_id"] == channel["id"]
    assert "test-channel-key" not in client.get("/api/permissions/operations").text


@pytest.mark.asyncio
async def test_worker_restart_replays_applied_tool_without_duplicate_side_effects(
    client, database, settings, monkeypatch
):
    designer = agent(client)
    policy(client, designer)
    tool_model(monkeypatch, change("Recovered expert"))
    complete = DemoProvider.complete
    reached = asyncio.Event()
    blocked_once = False

    async def interrupted(self, request):
        nonlocal blocked_once
        if any(m.get("role") == "tool" for m in request["messages"]) and not blocked_once:
            blocked_once = True
            reached.set()
            await asyncio.Event().wait()
        return await complete(self, request)

    monkeypatch.setattr(DemoProvider, "complete", interrupted)
    execution = send(client, space(client, designer), "@D 创建", key="crash-after-apply")
    worker = Worker(database, settings)
    try:
        for _ in range(200):
            await worker.tick()
            if reached.is_set():
                break
            await asyncio.sleep(0.01)
        assert reached.is_set()
        assert (
            len([a for a in client.get("/api/agents").json() if a["name"] == "Recovered expert"])
            == 1
        )
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)
    with database.transaction() as db:
        for run in db.scalars(select(IssueRun).where(IssueRun.status == "running")):
            run.lease_expires_at = 0
    await finish(database, settings, [execution["id"]])
    assert (
        len([a for a in client.get("/api/agents").json() if a["name"] == "Recovered expert"]) == 1
    )
    operations = client.get("/api/permissions/operations").json()
    assert len(operations) == 1 and operations[0]["status"] == "applied"
    with database.transaction() as db:
        assert db.scalar(select(StepAttempt).where(StepAttempt.status == "unknown")) is not None
