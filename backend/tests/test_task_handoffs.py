import asyncio

import pytest

from tests.test_conversations import finish, requests
from tests.test_permissions import change, policy, tool_model
from tests.test_task_stages import detail, role, stage, task, tick_until
from workbench.runtime.providers import DemoProvider
from workbench.worker import Worker


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_delegation_never_exceeds_frozen_scope(
    client, database, settings, monkeypatch, enabled
):
    owner, allowed, outside = (
        role(client, "指派主体"),
        role(client, "范围内"),
        role(client, "范围外"),
    )
    item = task(
        client,
        owner,
        run_settings={"allow_delegation": enabled, "delegate_agent_ids": [allowed["id"]]},
    )
    tool_model(
        monkeypatch,
        {"agent_id": outside["id"], "instruction": "越界调用"},
        name="workbench_delegate_task",
    )
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    current = detail(client, item)
    response = client.patch(
        "/api/conversations/" + item["id"],
        json={
            "title": current["title"],
            "description": current["description"],
            "expected_revision": current["revision"],
            "run_settings": {
                "allow_delegation": True,
                "delegate_agent_ids": [allowed["id"], outside["id"]],
            },
        },
    )
    assert response.status_code == 200
    await finish(database, settings, [execution["id"]])
    operations = client.get("/api/permissions/operations").json()
    assert operations[0]["status"] == "denied"
    assert [m["author_name"] for m in detail(client, item)["messages"]] == ["我", owner["name"]]
    definitions = requests(database, execution["id"])[0]["tools"]
    delegate = next((t for t in definitions if t["name"] == "workbench_delegate_task"), None)
    if enabled:
        assert delegate["parameters"]["properties"]["agent_id"]["enum"] == [allowed["id"]]
    else:
        assert delegate is None


@pytest.mark.asyncio
async def test_inflight_tool_response_is_saved_but_not_applied_outside_running(
    client, database, settings, monkeypatch
):
    owner = role(client, "暂停工具主体")
    policy(client, owner)
    tool_model(monkeypatch, change("只创建一次"))
    complete = DemoProvider.complete
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked(self, request):
        if not any(m.get("role") == "tool" for m in request["messages"]):
            entered.set()
            await release.wait()
        return await complete(self, request)

    monkeypatch.setattr(DemoProvider, "complete", blocked)
    item = task(client, owner)
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    stage(client, item, "review")
    release.set()
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "paused")
    assert not client.get("/api/permissions/operations").json()
    assert not any(a["name"] == "只创建一次" for a in client.get("/api/agents").json())
    stage(client, item, "running", "resume-tools")
    await finish(database, settings, [execution["id"]])
    assert len([a for a in client.get("/api/agents").json() if a["name"] == "只创建一次"]) == 1
    assert len(client.get("/api/permissions/operations").json()) == 1


@pytest.mark.asyncio
async def test_local_responsibility_can_authorize_next_library_role(client, database, settings):
    owner, target = role(client, "职责负责人"), role(client, "职责后继")
    item = task(client, owner)
    member = item["members"][0]
    duties = "完成初稿后 @职责后继 审查"
    response = client.patch(
        "/api/conversations/" + item["id"] + "/members/" + member["id"],
        json={
            "agent_version_id": owner["version_id"],
            "alias": member["alias"],
            "instructions": duties,
            "expected_revision": item["revision"],
        },
    )
    assert response.status_code == 200
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    await finish(database, settings, [execution["id"]])
    assert [m["author_name"] for m in detail(client, item)["messages"]] == [
        "我",
        owner["name"],
        target["name"],
    ]


@pytest.mark.asyncio
async def test_later_member_duties_supply_handoff_only_without_explicit_successor(
    client, database, settings
):
    owner, reviewer, final = role(client, "链首"), role(client, "链中"), role(client, "链尾")
    item = task(
        client,
        owner,
        "先起草，完成后 @链中 审查",
        members=[{"agent_version_id": reviewer["version_id"], "instructions": "审查后 @链尾 综合"}],
    )
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    assert [s["name"] for s in execution["steps"]] == [
        owner["name"],
        reviewer["name"],
        final["name"],
    ]
    await finish(database, settings, [execution["id"]])
    assert len(detail(client, item)["messages"]) == 4


def test_responsibility_cycles_are_rejected_without_creating_a_run(client):
    owner, second = role(client, "循环甲"), role(client, "循环乙")
    item = task(
        client,
        owner,
        members=[
            {"agent_version_id": owner["version_id"], "instructions": "完成后 @循环乙 接手"},
            {"agent_version_id": second["version_id"], "instructions": "完成后 @循环甲 接手"},
        ],
    )
    current = detail(client, item)
    response = client.post(
        "/api/conversations/" + item["id"] + "/stage",
        json={"stage": "running", "expected_revision": current["revision"]},
        headers={"Idempotency-Key": "no-cycle"},
    )
    assert response.status_code == 422 and response.json()["code"] == "plan_limit"
    assert detail(client, item)["stage"] == "prepare"
    assert not detail(client, item)["executions"]
