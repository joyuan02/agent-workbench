import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from tests.test_scoped_resources import connection
from workbench.capabilities.models import CapabilityOperation, CapabilitySetting
from workbench.capabilities.service import selected_snapshot
from workbench.channels.credentials import CredentialVault
from workbench.guidance.catalog import GuideArgs, describe
from workbench.resources.models import ServiceConnection
from workbench.runtime.models import AgentRun, IssueRun, RunStep
from workbench.runtime.providers import DemoProvider


def current_context(session):
    run = session.scalar(select(IssueRun))
    step = session.scalar(select(RunStep).where(RunStep.issue_run_id == run.id))
    record = session.scalar(
        select(AgentRun).where(
            AgentRun.issue_run_id == run.id,
            AgentRun.slot == step.slot,
        )
    )
    snapshot = deepcopy(selected_snapshot(run, step, record))
    # Override only the invoking step in a detached manifest; never mutate its persisted snapshot.
    local_run = SimpleNamespace(
        id=run.id,
        conversation_id=run.conversation_id,
        status=run.status,
        manifest=deepcopy(run.manifest),
    )
    local_run.manifest["steps"] = [
        {**definition, "actor_snapshot": snapshot} if definition["key"] == step.key else definition
        for definition in local_run.manifest["steps"]
    ]
    return local_run, step, snapshot


@pytest.mark.asyncio
async def test_arbitrary_role_queries_catalog_without_implying_permission_or_runtime_support(
    client,
    database,
    settings,
    monkeypatch,
):
    agent = role(client, "自由创建的平台问答者", ["platform_guide"])
    grant(client, agent, ["platform_guide", "workspace.run", "web.search", "tasks.inspect"])
    source = private(client, agent, {"capability_ids": ["platform_guide"]})
    other = client.post(
        "/api/conversations",
        json={
            "title": "OTHER-TASK-PRIVATE-TITLE",
            "description": "OTHER-BRANCH-SECRET",
        },
    )
    assert other.status_code == 201
    seen = []

    async def complete(_self, request):
        if request["messages"][-1].get("role") != "tool":
            assert "cap_platform_guide" in {tool["name"] for tool in request["tools"]}
            return call_result("cap_platform_guide", {})
        value = json.loads(request["messages"][-1]["content"])
        seen.append(value)
        entries = {entry["id"]: entry["current"] for entry in value["capabilities"]}
        assert entries["calculate"]["installed"] is True
        assert entries["calculate"]["selected"] is False
        assert entries["calculate"]["authorized"] is False
        assert entries["calculate"]["callable"] is False
        assert entries["platform_guide"]["selected"] is True
        assert entries["platform_guide"]["authorized"] is True
        assert entries["platform_guide"]["runtime_support"] is None
        assert entries["platform_guide"]["callable"] is None
        for identity in ("workspace.run", "web.search", "tasks.inspect"):
            assert entries[identity]["authorized"] is True
            assert entries[identity]["resource_ready"] is False
            assert entries[identity]["callable"] is False
        assert {f["id"] for f in value["features"]} >= {
            "workspace",
            "private",
            "agents",
            "skills",
            "runtime",
            "permissions",
            "planning",
            "diagnostics",
            "navigation",
        }
        assert value["validation"] == "local_configuration_only"
        encoded = json.dumps(value)
        assert "OTHER-TASK-PRIVATE-TITLE" not in encoded and "OTHER-BRANCH-SECRET" not in encoded
        assert "encrypted_credential" not in encoded and "agent_config" not in encoded
        return final("目录存在、当前选择、授权和运行时支持分别判断，未知状态仍待验证。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, source).status_code == 202
    await pump(database, settings)
    assert len(seen) == 1
    with database.transaction() as session:
        operation = session.scalar(select(CapabilityOperation))
        assert operation.capability_id == "platform_guide" and operation.status == "applied"
        assert session.scalar(select(IssueRun)).status == "succeeded"


@pytest.mark.asyncio
async def test_guide_uses_selected_step_profile_and_live_revocation_and_global_switch(
    client,
    database,
    settings,
    monkeypatch,
):
    agent = role(client, capabilities=["platform_guide", "calculate"])
    grant(client, agent, ["platform_guide", "calculate"])
    source = private(client, agent)
    checked = []

    async def complete(_self, request):
        if request["messages"][-1].get("role") == "tool":
            result = json.loads(request["messages"][-1]["content"])
            assert [entry["id"] for entry in result["capabilities"]] == ["calculate"]
            return final()
        with database.transaction() as session:
            run, step, snapshot = current_context(session)
            snapshot["effective_runtime"] = {"profile": {"tools": True}}
            args = GuideArgs(capability_id="calculate")

            def current():
                return describe(session, run, step, args)["capabilities"][0]["current"]

            assert current()["callable"] is True
            snapshot["effective_runtime"]["profile"]["tools"] = False
            assert current()["runtime_support"] is False
            assert current()["callable"] is False
            snapshot["effective_runtime"]["profile"]["tools"] = True
            snapshot["runtime_driver"] = {
                "kind": "agent_executor",
                "controls": {"platform_tools": False},
            }
            assert current()["runtime_support"] is False
            assert current()["callable"] is False
            snapshot["runtime_driver"] = {"kind": "model", "controls": {}}
            from workbench.capabilities.authorization import freeze_authority
            from workbench.catalog.models import Agent
            from workbench.catalog.schemas import AgentPublish
            from workbench.catalog.service import describe_agent, publish_agent

            original = describe_agent(session, session.get(Agent, agent["id"]))
            changed = publish_agent(
                session,
                agent["id"],
                AgentPublish(
                    name=original["name"],
                    description=original["description"],
                    expected_revision=original["revision"],
                    config={**original["config"], "capability_ids": ["platform_guide"]},
                ),
            )
            assert current()["authorized"] is False and current()["callable"] is False
            publish_agent(
                session,
                agent["id"],
                AgentPublish(
                    name=original["name"],
                    description=original["description"],
                    expected_revision=changed["revision"],
                    config=original["config"],
                ),
            )
            assert "calculate" in freeze_authority(session, agent["id"])["capability_ids"]
            session.add(CapabilitySetting(id="calculate", enabled=False, provider_version="1"))
            session.flush()
            assert current()["enabled"] is False and current()["callable"] is False
            setting = session.get(CapabilitySetting, "calculate")
            setting.enabled = True
            session.flush()
            assert current()["callable"] is True
            checked.append(True)
        return call_result("cap_platform_guide", {"capability_id": "calculate"})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, source).status_code == 202
    await pump(database, settings)
    assert checked == [True]
    with database.transaction() as session:
        assert session.scalar(select(IssueRun)).status == "succeeded"


@pytest.mark.asyncio
async def test_guide_checks_frozen_service_revision_without_decrypting_or_network(
    client,
    database,
    settings,
    monkeypatch,
):
    service = connection(client)
    agent = role(client, capabilities=["platform_guide", "web.search"])
    grant(client, agent, ["platform_guide", "web.search"])
    source = private(client, agent)
    checked = []

    def forbidden_decrypt(*_args, **_kwargs):
        raise AssertionError("Guide must not decrypt credentials")

    async def forbidden_network(*_args, **_kwargs):
        raise AssertionError("Guide must not probe external services")

    async def complete(_self, request):
        if request["messages"][-1].get("role") == "tool":
            value = json.loads(request["messages"][-1]["content"])
            assert value["capabilities"][0]["current"]["resource_ready"] is True
            assert "test-private-service-key" not in json.dumps(value)
            return final()
        with database.transaction() as session:
            run, step, snapshot = current_context(session)
            snapshot["effective_runtime"] = {"profile": {"tools": True}}
            args = GuideArgs(capability_id="web.search")

            def current():
                return describe(session, run, step, args)["capabilities"][0]["current"]

            assert current()["resource_ready"] is True
            row = session.get(ServiceConnection, service["id"])
            row.enabled = False
            session.flush()
            assert current()["resource_ready"] is False
            row.enabled, row.revision = True, row.revision + 1
            session.flush()
            assert current()["resource_ready"] is False
            row.revision -= 1
            session.flush()
            assert current()["resource_ready"] is True
            checked.append(True)
        return call_result("cap_platform_guide", {"capability_id": "web.search"})

    monkeypatch.setattr(CredentialVault, "decrypt", forbidden_decrypt)
    monkeypatch.setattr("workbench.resources.research.tavily_request", forbidden_network)
    monkeypatch.setattr("workbench.resources.gateway.gateway_request", forbidden_network)
    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert (
        send(
            client, source, research={"mode": "search", "connection_id": service["id"]}
        ).status_code
        == 202
    )
    await pump(database, settings)
    assert checked == [True]
    with database.transaction() as session:
        assert session.scalar(select(IssueRun)).status == "succeeded"


def test_guide_rejects_cross_task_selectors_and_invalid_identifiers():
    for data in (
        {"run_id": "other-task"},
        {"step_id": "peer-branch"},
        {"capability_id": ""},
        {"capability_id": "x" * 51},
    ):
        with pytest.raises(ValidationError):
            GuideArgs.model_validate(data)
