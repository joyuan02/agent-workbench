"""Cross-boundary behavior: arbitrary roles, versioned extensions, scopes and recovery."""

import asyncio
import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from workbench.capabilities.models import CapabilityOperation
from workbench.channels.adapters import ModelTransport, transports
from workbench.channels.transport import Completion
from workbench.runtime.models import IssueRun, StepAttempt
from workbench.runtime.providers import DemoProvider, ModelResult


def role(client, name="用户新角色", capabilities=None, **model):
    response = client.post(
        "/api/agents",
        json={
            "name": name,
            "config": {
                "instructions": "按任务要求完成本步骤，使用实际获授权的功能并交付正文。",
                "capability_ids": capabilities or [],
                "model": {"provider": "demo", **model},
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def grant(client, agent, identities):
    """Enable capabilities through the sole owner-facing agent configuration."""
    current = next(a for a in client.get("/api/agents").json() if a["id"] == agent["id"])
    if set(current["config"].get("capability_ids", [])) == set(identities):
        return current
    response = client.post(
        "/api/agents/" + agent["id"] + "/versions",
        json={
            "name": current["name"],
            "description": current["description"],
            "expected_revision": current["revision"],
            "config": {**current["config"], "capability_ids": identities},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def private(client, agent, options=None):
    response = client.post(
        "/api/conversations",
        json={
            "kind": "private",
            "title": "框架验证",
            "members": [{"agent_version_id": agent["version_id"]}],
            "run_settings": {"execution": options or {}},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def send(client, item, **extra):
    return client.post(
        f"/api/conversations/{item['id']}/messages",
        json={"content": "完成指定工作，并给出结果与依据。", **extra},
        headers={"Idempotency-Key": "framework-message"},
    )


def final(content="已根据指定输入完成计算和检查，以下是完整的结果与依据。"):
    return ModelResult("## 交付正文\n\n" + content * 4, {}, "demo")


def call_result(name, arguments, number="call-1"):
    call = {"id": number, "name": name, "arguments": arguments}
    continuation = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": number,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ],
    }
    return ModelResult("", {}, "demo", (call,), (continuation,))


@pytest.mark.asyncio
async def test_arbitrary_role_calls_independent_capability_and_records_receipt(
    client, database, settings, monkeypatch
):
    agent = role(client, "完全自建的角色", ["calculate"])
    grant(client, agent, ["calculate"])
    item = private(client, agent)
    seen = []

    async def complete(_self, request):
        seen.append(request)
        if request["messages"][-1].get("role") == "tool":
            assert json.loads(request["messages"][-1]["content"])["result"] == "42"
            return final("计算结果是42，运算由工作台计算功能执行。")
        assert "cap_calculate" in {t["name"] for t in request["tools"]}
        return call_result("cap_calculate", {"expression": "6 * 7"})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    with database.transaction() as db:
        operations = list(db.scalars(select(CapabilityOperation)))
        assert len(operations) == 1 and operations[0].status == "applied"
        assert operations[0].result["result"] == "42"
        assert db.scalar(select(IssueRun)).status == "succeeded"
        attempts = list(db.scalars(select(StepAttempt)))
        assert len(attempts) == 2
        assert attempts[-1].request["capabilities"][0]["version"] == "1"
    assert len(seen) == 2


def test_task_selection_only_reduces_enabled_features_and_never_mutates_role(client, database):
    agent = role(client, capabilities=["calculate", "platform_guide"])
    item = private(client, agent)
    response = send(client, item, execution={"capability_ids": ["simulate"]})
    assert response.status_code == 403
    response = send(
        client, item, execution={"capability_ids": ["calculate"], "max_output_tokens": 999}
    )
    assert response.status_code == 202, response.text
    from workbench.conversations.models import ConversationExecution

    with database.transaction() as db:
        participant = db.get(ConversationExecution, response.json()["id"]).plan["participants"][0]
        assert participant["agent_config"]["model"]["max_output_tokens"] == 999
        assert participant["agent_config"]["capability_ids"] == ["calculate"]
        assert participant["capability_authorization"]["capability_ids"] == [
            "calculate",
            "platform_guide",
        ]
    current = next(a for a in client.get("/api/agents").json() if a["id"] == agent["id"])
    assert current["config"]["capability_ids"] == ["calculate", "platform_guide"]
    assert current["config"]["model"]["max_output_tokens"] == 2000


@pytest.mark.asyncio
async def test_live_revocation_prevents_capability_invocation(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["calculate"])
    grant(client, agent, ["calculate"])
    item = private(client, agent)
    assert send(client, item).status_code == 202
    grant(client, agent, [])
    called = []

    async def complete(_self, request):
        called.append(request)
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    await pump(database, settings)
    assert not called
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "failed"
        assert not list(db.scalars(select(CapabilityOperation)))


@pytest.mark.asyncio
async def test_dependency_queue_starts_successor_while_unrelated_branch_runs(
    client, database, settings, monkeypatch
):
    agents = [role(client, name) for name in ["节点甲", "节点乙", "节点丙", "节点丁"]]
    task = client.post(
        "/api/conversations",
        json={
            "title": "依赖调度",
            "owner_agent_id": agents[0]["id"],
            "description": "先完成初始化",
        },
    ).json()
    start = client.post(
        f"/api/conversations/{task['id']}/stage",
        json={"stage": "running", "expected_revision": task["revision"]},
        headers={"Idempotency-Key": "start-graph"},
    )
    assert start.status_code == 200, start.text
    await pump(database, settings)
    release = asyncio.Event()
    order = []

    async def complete(_self, request):
        instruction = json.loads(request["messages"][-1]["content"])["my_step"]
        order.append(instruction + ":start")
        if instruction == "slow":
            await asyncio.wait_for(release.wait(), timeout=3)
        if instruction == "successor":
            release.set()
        order.append(instruction + ":end")
        return final(instruction + "步骤的完整交付内容与检查结果。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    steps = [
        {"key": "root", "agent_id": agents[0]["id"], "instruction": "root"},
        {"key": "fast", "agent_id": agents[1]["id"], "instruction": "fast", "depends_on": ["root"]},
        {"key": "slow", "agent_id": agents[2]["id"], "instruction": "slow", "depends_on": ["root"]},
        {
            "key": "successor",
            "agent_id": agents[3]["id"],
            "instruction": "successor",
            "depends_on": ["fast"],
            "input_step_keys": [],
        },
    ]
    response = send(client, task, steps=steps, intent="new_round")
    assert response.status_code == 202, response.text
    current = client.get(f"/api/conversations/{task['id']}").json()
    start = client.post(
        f"/api/conversations/{task['id']}/stage",
        json={"stage": "running", "expected_revision": current["revision"]},
        headers={"Idempotency-Key": "restart-graph"},
    )
    assert start.status_code == 200, start.text
    await pump(database, settings)
    assert order.index("successor:start") < order.index("slow:end")
    with database.transaction() as db:
        request = next(
            a.request
            for a in db.scalars(select(StepAttempt))
            if a.request.get("phase") == "conversation"
            and json.loads(a.request["messages"][-1]["content"])["my_step"] == "successor"
        )
        assert request["input_ids"] == []


@pytest.mark.parametrize(
    "steps,code",
    [
        ([{"key": "one", "depends_on": ["one"]}], "plan_cycle"),
        ([{"key": "one", "depends_on": ["missing"]}], "plan_dependency"),
        ([{"key": "one", "input_step_keys": ["two"]}, {"key": "two"}], "plan_context"),
    ],
)
def test_invalid_graph_rejected_before_model_calls(client, steps, code):
    agent = role(client)
    item = client.post("/api/conversations", json={"title": "图校验"}).json()
    response = client.post(
        f"/api/conversations/{item['id']}/plan",
        json={
            "content": "检查安排",
            "steps": [{"agent_id": agent["id"], "instruction": "完成工作", **s} for s in steps],
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


@pytest.mark.asyncio
async def test_new_model_adapter_needs_no_vendor_enum_or_task_branch(client, database, settings):
    seen = []

    async def custom(
        config, key, messages, model, temperature, max_output_tokens, tools=None, **kwargs
    ):
        seen.append((config.vendor, model, config.adapter_version))
        return Completion(final().content, {"input_tokens": 12, "output_tokens": 23})

    transports.register(
        "test-model", "1", ModelTransport("test-model", "1", "测试协议", ("test_wire",), custom)
    )
    channel = client.post(
        "/api/channels",
        json={
            "name": "新厂商连接",
            "config": {
                "vendor": "another-vendor",
                "protocol": "test_wire",
                "adapter_id": "test-model",
                "adapter_version": "1",
                "base_url": "http://127.0.0.1:8888",
                "default_model": "custom-model",
                "requires_api_key": False,
            },
        },
    )
    assert channel.status_code == 201, channel.text
    agent = role(client, provider="channel", channel_id=channel.json()["id"])
    item = private(client, agent)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    assert seen == [("another-vendor", "custom-model", "1")]
    with database.transaction() as db:
        attempt = db.scalar(select(StepAttempt))
        assert attempt.request["channel"]["effective_config"]["adapter_id"] == "test-model"
        assert db.scalar(select(IssueRun)).status == "succeeded"


def test_capability_switch_is_version_guarded_and_independent_of_agent_names(client):
    capability = client.get("/api/capabilities").json()[0]
    response = client.patch(
        "/api/capabilities/" + capability["id"],
        json={"enabled": False, "expected_revision": capability["revision"]},
    )
    assert response.status_code == 200
    assert (
        client.patch(
            "/api/capabilities/" + capability["id"],
            json={"enabled": True, "expected_revision": capability["revision"]},
        ).status_code
        == 409
    )


def test_evaluation_uses_same_cases_and_records_exact_checks(client):
    data = {
        "title": "候选方案对照",
        "cases": [{"key": "case1", "required_text": ["约束"], "split": "test"}],
        "candidates": [
            {"key": "baseline", "label": "原配置", "outputs": {"case1": "只有结论"}},
            {"key": "candidate", "label": "候选配置", "outputs": {"case1": "约束与结论"}},
        ],
    }
    response = client.post("/api/evaluations", json=data)
    assert response.status_code == 201, response.text
    result = response.json()
    assert [r["passed"] for r in result["results"]] == [0, 1]
    data["cases"][0]["required_text"] = ["另一个要求"]
    assert client.get("/api/evaluations/" + result["id"]).json()["config"]["cases"][0][
        "required_text"
    ] == ["约束"]
    data["candidates"][1]["outputs"] = {"different-case": "约束"}
    assert client.post("/api/evaluations", json=data).status_code == 422


@pytest.mark.asyncio
async def test_rule_environment_rejects_illegal_action_without_mutating_state():
    from workbench.simulation.environment import SimulateArgs, simulate

    spec = {
        "initial": {"budget": 10, "progress": 0},
        "lower_bounds": {"budget": 0},
        "goals_at_least": {"progress": 2},
        "actions": [{"name": "work", "changes": {"budget": -6, "progress": 1}}],
    }
    result = await simulate(SimulateArgs(environment=spec, actions=["work", "work"]), {})
    assert result["legal"] is False and result["goal_met"] is False
    assert result["state"] == {"budget": 4, "progress": 1}
    assert result["trajectory"][-1]["status"] == "constraint_violation"
