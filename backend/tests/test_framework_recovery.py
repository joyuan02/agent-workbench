import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.registry import register
from workbench.common import StrictModel
from workbench.errors import DomainError
from workbench.framework.contracts import CapabilityProvider
from workbench.runtime.models import IssueRun
from workbench.runtime.providers import DemoProvider


@pytest.mark.asyncio
async def test_saved_capability_result_is_not_executed_again_on_retry(
    client, database, settings, monkeypatch
):
    invoked = []

    async def invoke(_args, context):
        # A write here would block if the framework held its SQLite write transaction.
        with database.transaction() as db:
            from workbench.permissions.policy import write_audit

            write_audit(db, "test.provider", "外部执行边界验证", {})
        invoked.append(context["operation_id"])
        return {"value": 42}

    register(
        CapabilityProvider("test_replay", "1", "恢复检查", "测试恢复", "测试", StrictModel, invoke)
    )
    agent = role(client, capabilities=["test_replay"])
    grant(client, agent, ["test_replay"])
    item = private(client, agent)
    count = 0

    async def complete(_self, request):
        nonlocal count
        count += 1
        if count == 1:
            return call_result("cap_test_replay", {})
        if count == 2:
            raise DomainError("provider_connection", "模拟模型后续调用失败")
        assert json.loads(request["messages"][-1]["content"])["value"] == 42
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "failed"
    execution = client.get("/api/conversations/" + item["id"]).json()["executions"][0]
    response = client.post(
        "/api/conversation-executions/" + execution["id"] + "/actions",
        json={"action": "retry"},
        headers={"Idempotency-Key": "retry-capability"},
    )
    assert response.status_code == 200, response.text
    await pump(database, settings)
    assert len(invoked) == 1
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        assert len(list(db.scalars(select(CapabilityOperation)))) == 1


@pytest.mark.asyncio
async def test_large_results_are_saved_and_paged_only_by_same_step(
    client, database, settings, monkeypatch
):
    async def invoke(_args, _context):
        return {"text": "Z" * 25000}

    register(
        CapabilityProvider("test_large", "1", "长结果", "测试按需读取", "测试", StrictModel, invoke)
    )
    agent = role(client, capabilities=["test_large"])
    grant(client, agent, ["test_large"])
    item = private(client, agent)
    turns = 0

    async def complete(_self, request):
        nonlocal turns
        turns += 1
        if turns == 1:
            return call_result("cap_test_large", {})
        last = json.loads(request["messages"][-1]["content"])
        if turns == 2:
            assert last["total_chars"] > 25000
            assert "workbench_read_context" in {t["name"] for t in request["tools"]}
            return call_result(
                "workbench_read_context",
                {"source_id": last["source_id"], "start": 10000, "length": 16000},
                "call-2",
            )
        assert last["status"] == "applied" and "Z" * 1000 in last["text"]
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    assert turns == 3
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        row = db.scalar(select(CapabilityOperation))
        assert row.storage_key and row.content_hash


@pytest.mark.asyncio
async def test_task_and_step_overrides_resolve_without_changing_role(
    client, database, settings, monkeypatch
):
    first = client.post("/api/skills", json={"name": "默认方法", "content": "使用默认方法"}).json()
    second = client.post("/api/skills", json={"name": "临时方法", "content": "使用临时方法"}).json()
    agent = client.post(
        "/api/agents",
        json={
            "name": "任意新角色",
            "config": {"instructions": "执行任务", "skill_version_ids": [first["id"]]},
        },
    ).json()
    item = private(client, agent, {"max_output_tokens": 900})
    seen = []

    async def complete(_self, request):
        seen.append((request["model_spec"]["max_output_tokens"], request["skill_ids"]))
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = send(
        client,
        item,
        execution={
            "max_output_tokens": 1000,
            "add_skill_ids": [second["id"]],
            "exclude_skill_ids": [first["id"]],
        },
        steps=[
            {"key": "one", "agent_id": agent["id"], "instruction": "处理输入"},
            {
                "key": "two",
                "agent_id": agent["id"],
                "instruction": "检查输入",
                "depends_on": ["one"],
                "input_step_keys": [],
            },
        ],
        step_overrides={
            "two": {
                "max_output_tokens": 1200,
                "add_skill_ids": [first["id"]],
                "exclude_skill_ids": [second["id"]],
            }
        },
    )
    assert response.status_code == 202, response.text
    await pump(database, settings)
    assert seen == [(1000, [second["id"]]), (1200, [first["id"]])]
    current = next(a for a in client.get("/api/agents").json() if a["id"] == agent["id"])
    assert current["config"]["skill_version_ids"] == [first["id"]]


def test_incremental_memory_keeps_other_entries_and_rejects_stale_revision(client):
    agent = role(client)
    item = client.post(
        "/api/conversations", json={"title": "增量记忆", "owner_agent_id": agent["id"]}
    ).json()
    path = f"/api/conversations/{item['id']}/memory"
    memory = client.get(path).json()
    base = {"expected_revision": memory["revision"], "expected_epoch": memory["epoch"]}
    entry = {"id": "entry-a", "text": "待验证假设", "kind": "assumption"}
    response = client.patch(path, json={**base, "upserts": [entry]})
    assert response.status_code == 200, response.text
    saved = response.json()
    first = saved["document"]["entries"][0]
    next_response = client.patch(
        path,
        json={
            "expected_revision": saved["revision"],
            "expected_epoch": saved["epoch"],
            "upserts": [{"id": "entry-b", "text": "第二条假设", "kind": "assumption"}],
        },
    )
    assert next_response.status_code == 200, next_response.text
    assert next_response.json()["document"]["entries"][0] == first
    assert client.patch(path, json={**base, "upserts": [entry]}).status_code == 409


def test_replacement_implementation_is_selected_without_rebinding_agents(client, database):
    async def implementation(_args, _context):
        return {"value": 1}

    register(
        CapabilityProvider(
            "test_versions",
            "1",
            "可替换功能",
            "版本一",
            "测试",
            StrictModel,
            implementation,
            implementation_id="local",
        )
    )
    register(
        CapabilityProvider(
            "test_versions",
            "2",
            "可替换功能",
            "版本二",
            "测试",
            StrictModel,
            implementation,
            implementation_id="alternative",
        )
    )
    capability = next(
        c for c in client.get("/api/capabilities").json() if c["id"] == "test_versions"
    )
    assert len(capability["implementations"]) == 2
    changed = client.patch(
        "/api/capabilities/test_versions",
        json={
            "enabled": True,
            "provider_version": "1",
            "expected_revision": capability["revision"],
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["provider_id"] == "local"
    agent = role(client, capabilities=["test_versions"])
    grant(client, agent, ["test_versions"])
    response = send(client, private(client, agent))
    assert response.status_code == 202
    from workbench.conversations.models import ConversationExecution

    with database.transaction() as db:
        execution = db.get(ConversationExecution, response.json()["id"])
        assert execution.plan["participants"][0]["capabilities"][0]["version"] == "1"


@pytest.mark.asyncio
async def test_custom_executor_driver_and_configuration_controls(client, database, settings):
    from workbench.framework.drivers import RuntimeDriver, register_driver

    observed = []

    class Executor:
        async def complete(self, request):
            observed.append(request["runtime_driver"])
            return final()

    def freeze(_model, _channel, _settings):
        return {"effective_runtime": None, "configured_connection": None}

    register_driver(
        RuntimeDriver(
            "custom-executor",
            "1",
            "自定义执行器",
            "agent_executor",
            lambda _s, _d: Executor(),
            freeze,
            controls={"instructions": True, "context_isolation": True},
        )
    )
    agent = role(client, provider="custom-executor")
    assert send(client, private(client, agent)).status_code == 202
    await pump(database, settings)
    assert observed[0]["kind"] == "agent_executor"
    register_driver(
        RuntimeDriver(
            "unknown-executor",
            "1",
            "待验证执行器",
            "agent_executor",
            lambda _s, _d: Executor(),
            freeze,
        )
    )
    agent = role(client, provider="unknown-executor")
    response = send(client, private(client, agent))
    assert response.status_code == 422
    assert response.json()["code"] == "executor_configuration_unsupported"


def test_missing_implementation_version_does_not_break_other_capabilities(client, database):
    from workbench.capabilities.models import CapabilitySetting

    with database.transaction() as db:
        db.add(CapabilitySetting(id="calculate", enabled=True, provider_version="removed-version"))
    response = client.get("/api/capabilities")
    assert response.status_code == 200, response.text
    calculate = next(c for c in response.json() if c["id"] == "calculate")
    assert calculate["available"] is False and calculate["enabled"] is False
    assert next(c for c in response.json() if c["id"] == "simulate")["available"] is True
    fixed = client.patch(
        "/api/capabilities/calculate",
        json={"enabled": True, "provider_version": "1", "expected_revision": calculate["revision"]},
    )
    assert fixed.status_code == 200 and fixed.json()["available"] is True
