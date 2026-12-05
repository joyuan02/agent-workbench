"""Functional authority comes only from agent configuration; management stays separate."""

import json
from copy import deepcopy

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.authorization import (
    authorize_capability,
    freeze_authority,
    frozen_authority,
)
from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.service import freeze_capabilities
from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.schemas import AgentCreate
from workbench.config import PROJECT_ROOT
from workbench.errors import DomainError
from workbench.permissions.models import AgentPolicy, AuditEntry
from workbench.permissions.policy import Actor
from workbench.permissions.schemas import PolicyConfig
from workbench.permissions.tools import AgentChange
from workbench.runtime.models import AgentRun, IssueRun
from workbench.runtime.protocol import WORKER_PREFIX
from workbench.runtime.providers import DemoProvider


def policy(client, agent):
    return client.get("/api/permissions/agents/" + agent["id"]).json()


def save_management(client, agent, **config):
    previous = policy(client, agent)
    response = client.put(
        "/api/permissions/agents/" + agent["id"],
        json={
            "expected_revision": previous["revision"],
            "config": {**previous["config"], **config},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_agent_function_selection_is_authority_without_any_management_policy(client, database):
    agent = role(client, capabilities=["calculate"])
    current = policy(client, agent)
    assert current["capability_authority"] == "agent_config"
    assert current["revision"] == 0
    assert current["selected_capability_ids"] == ["calculate"]
    assert current["agent_revision"] == agent["revision"]
    assert "capability_ids" not in current["config"]
    assert client.get("/api/health").json()["capability_authority"] == "agent_config"
    assert send(client, private(client, agent)).status_code == 202
    with database.transaction() as db:
        assert db.get(AgentPolicy, agent["id"]) is None
        assert freeze_authority(db, agent["id"])["capability_ids"] == ["calculate"]


def test_management_save_never_publishes_or_changes_function_selection(client):
    agent = role(client, capabilities=["calculate"])
    stored = save_management(client, agent, rules={"agents.create": {"mode": "allow"}})
    current = next(a for a in client.get("/api/agents").json() if a["id"] == agent["id"])
    assert current == agent
    updated = grant(client, agent, ["platform_guide"])
    assert updated["config"]["capability_ids"] == ["platform_guide"]
    after = policy(client, agent)
    assert after["config"] == stored["config"]
    assert after["revision"] == stored["revision"]
    assert after["selected_capability_ids"] == ["platform_guide"]


@pytest.mark.parametrize(
    "legacy",
    [
        {"config": {"capability_ids": ["calculate"]}},
        {"config": {"capability_ids": []}},
        {"sync_capabilities": True},
    ],
)
def test_old_management_sync_requests_fail_explicitly_without_partial_writes(client, legacy):
    agent = role(client)
    previous = policy(client, agent)
    response = client.put(
        "/api/permissions/agents/" + agent["id"],
        json={
            "expected_revision": 0,
            "config": {
                **previous["config"],
                "rules": {"agents.create": {"mode": "allow"}},
                **legacy.get("config", {}),
            },
            **{k: v for k, v in legacy.items() if k != "config"},
        },
    )
    assert response.status_code == 409, response.text
    assert "智能体页面" in response.json()["message"]
    assert policy(client, agent) == previous


def test_cached_agent_editor_transport_fields_do_not_touch_management_permissions(client):
    agent = role(client)
    permission = save_management(client, agent, protected=True)
    response = client.post(
        "/api/agents/" + agent["id"] + "/versions",
        json={
            "name": agent["name"],
            "description": agent["description"],
            "expected_revision": agent["revision"],
            "sync_capabilities": True,
            "expected_policy_revision": 0,
            "config": {**agent["config"], "capability_ids": ["calculate"]},
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["config"]["capability_ids"] == ["calculate"]
    after = policy(client, agent)
    assert after["config"] == permission["config"]
    assert after["revision"] == permission["revision"]


def test_management_and_agent_tools_cannot_authorize_functionality(client):
    with pytest.raises(ValidationError):
        PolicyConfig.model_validate({"capability_ids": ["calculate"]})
    with pytest.raises(ValidationError):
        AgentCreate.model_validate(
            {
                "name": "Injected owner flag",
                "config": {"instructions": "test"},
                "sync_capabilities": True,
            }
        )
    for extra in [{"capability_ids": ["calculate"]}, {"sync_capabilities": True}]:
        with pytest.raises(ValidationError):
            AgentChange.model_validate(
                {
                    "kind": "create",
                    "name": "Created role",
                    "instructions": "test",
                    **extra,
                }
            )


def test_task_cannot_expand_features_even_if_legacy_policy_contains_extra_grants(client, database):
    agent = role(client)
    with database.transaction() as db:
        db.add(
            AgentPolicy(
                agent_id=agent["id"],
                config={
                    **PolicyConfig().model_dump(),
                    "capability_ids": ["calculate"],
                },
            )
        )
    current = policy(client, agent)
    assert "capability_ids" not in current["config"]
    assert (
        send(
            client, private(client, agent), execution={"capability_ids": ["calculate"]}
        ).status_code
        == 403
    )


def test_new_features_never_expand_an_existing_execution_snapshot(client, database):
    agent = role(client)
    assert send(client, private(client, agent)).status_code == 202
    grant(client, agent, ["calculate"])
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        # Dispatch may not have run yet: the conversation's submitted plan is still authoritative.
        from workbench.conversations.models import ConversationExecution

        submitted = db.scalar(select(ConversationExecution)).plan["participants"][0]
        authority = deepcopy(submitted["capability_authorization"])
        assert authority["capability_ids"] == []
        actor = Actor(agent["id"], run.id if run else "submitted", None, None, {}, authority)
        with pytest.raises(DomainError, match="启动时未启用"):
            authorize_capability(db, actor, "calculate")


@pytest.mark.asyncio
async def test_expired_scoped_management_rights_and_quotas_do_not_disable_normal_tools(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["calculate"])
    other = private(client, role(client, "Another actor"))
    save_management(
        client,
        agent,
        rules={"agents.create": {"mode": "allow"}},
        expires_at=1,
        conversation_ids=[other["id"]],
        max_tool_calls_per_task=1,
    )
    receipts = []

    async def complete(_self, request):
        if request["messages"][-1].get("role") == "tool":
            receipts.append(json.loads(request["messages"][-1]["content"]))
            assert receipts[-1]["result"] == "42"
            if len(receipts) == 2:
                return final("The verified calculation result is 42.")
        assert "cap_calculate" in {tool["name"] for tool in request["tools"]}
        return call_result("cap_calculate", {"expression": "6*7"}, "calc-" + str(len(receipts)))

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, private(client, agent)).status_code == 202
    await pump(database, settings)
    assert len(receipts) == 2
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        assert len(list(db.scalars(select(CapabilityOperation)))) == 2


@pytest.mark.asyncio
async def test_live_removal_stops_queued_calls_without_rewriting_frozen_input(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["calculate"])
    assert send(client, private(client, agent)).status_code == 202
    grant(client, agent, [])
    seen = []

    async def complete(_self, request):
        seen.append(request)
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    await pump(database, settings)
    assert not seen
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "failed"
        frozen = db.scalar(select(AgentRun)).snapshot
        assert frozen["capability_authorization"]["capability_ids"] == ["calculate"]
        assert frozen["agent_config"]["capability_ids"] == ["calculate"]


def test_legacy_frozen_calls_keep_old_expiry_and_intersect_current_agent_config(client, database):
    agent = role(client, capabilities=["calculate"])
    snapshot = {
        "permissions": {
            "config": {
                **PolicyConfig().model_dump(),
                "capability_ids": ["calculate"],
            }
        }
    }
    authority = frozen_authority(snapshot)
    actor = Actor(agent["id"], "old-run", None, None, {}, authority)
    with database.transaction() as db:
        authorize_capability(db, actor, "calculate")
        expired = Actor(
            agent["id"],
            "old-run",
            None,
            None,
            {},
            {
                **authority,
                "scope": {**authority["scope"], "expires_at": 1},
            },
        )
        with pytest.raises(DomainError, match="已过期"):
            authorize_capability(db, expired, "calculate")
    grant(client, agent, [])
    with database.transaction() as db:
        with pytest.raises(DomainError, match="智能体配置中移除"):
            authorize_capability(db, actor, "calculate")


def test_runtime_requirements_still_apply_and_policy_cannot_be_used_as_authority(client, database):
    agent = role(client, capabilities=["calculate"])
    with database.transaction() as db:
        with pytest.raises(DomainError, match="不支持"):
            freeze_capabilities(
                db, ["calculate"], freeze_authority(db, agent["id"]), {"tools": False}
            )
        with pytest.raises(DomainError, match="必须来自智能体配置"):
            freeze_capabilities(db, ["calculate"], {"config": {"capability_ids": ["calculate"]}})


def test_migration_removes_only_duplicate_grants_and_preserves_roles_history_and_management(
    database,
):
    config = Config(str(PROJECT_ROOT / "backend/alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend/migrations"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "ff130a012000")
    original = AgentCreate(
        name="Existing",
        config={
            "instructions": "Must not change",
            "capability_ids": ["calculate"],
        },
    ).config.model_dump()
    management = {
        **PolicyConfig().model_dump(),
        "rules": {
            "agents.create": {
                "mode": "allow",
                "scope": "all",
                "agent_ids": [],
                "allow_protected": False,
            },
        },
        "expires_at": 4102444800,
        "protected": True,
    }
    with database.transaction() as db:
        agent = Agent(name="Existing")
        db.add(agent)
        db.flush()
        identity = agent.id
        db.add(AgentVersion(agent_id=identity, version=1, config=original))
        db.add(
            AgentPolicy(
                agent_id=identity,
                revision=7,
                config={
                    **management,
                    "capability_ids": ["web.search", "simulate"],
                },
            )
        )
    database.migrate()
    database.migrate()  # No repeated revision bumps or duplicate migration audits.
    with database.transaction() as db:
        record = db.get(AgentPolicy, identity)
        assert record.config == management
        assert record.revision == 8
        versions = list(db.scalars(select(AgentVersion)))
        assert len(versions) == 1 and versions[0].config == original
        events = list(
            db.scalars(select(AuditEntry).where(AuditEntry.action == "permissions.migrate"))
        )
        assert len(events) == 1
        assert events[0].details["removed_capability_ids"] == ["web.search", "simulate"]
        assert db.connection().exec_driver_sql("PRAGMA foreign_key_check").first() is None


@pytest.mark.parametrize(
    "owner,age,blocked",
    [
        ("worker-old", 0, True),
        (f"{WORKER_PREFIX}current", 0, False),
        ("worker-v11-old", 0, True),
        ("worker-v10-old", 0, True),
        ("worker-v8-old", 0, True),
        ("worker-v5-old", 0, True),
        ("worker-v4-old", 0, True),
        ("worker-v3-old", 0, True),
        ("worker-v2-old", 0, True),
        ("worker-old", 30, False),
    ],
)
def test_mixed_worker_versions_block_new_execution_before_queueing(
    client, database, owner, age, blocked
):
    from workbench.common import now
    from workbench.conversations.models import ConversationExecution
    from workbench.runtime.models import WorkerHeartbeat

    agent = role(client)
    source = private(client, agent)
    with database.transaction() as db:
        db.add(WorkerHeartbeat(owner=owner, last_seen=now() - age, concurrency=1))
    response = send(client, source)
    assert response.status_code == (409 if blocked else 202), response.text
    assert client.get("/api/health").json()["incompatible_workers"] == int(blocked)
    if blocked:
        assert "API 和 Worker" in response.json()["message"]
        with database.transaction() as db:
            assert db.scalar(select(ConversationExecution)) is None


def test_mixed_worker_versions_block_direct_workflow_start(client, database):
    from tests.conftest import create_single
    from workbench.common import now
    from workbench.runtime.models import WorkerHeartbeat, WorkflowRun

    issue = create_single(client)
    with database.transaction() as db:
        db.add(WorkerHeartbeat(owner="worker-legacy", last_seen=now(), concurrency=1))
    response = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "mixed-worker"},
    )
    assert response.status_code == 409, response.text
    with database.transaction() as db:
        assert db.scalar(select(WorkflowRun)) is None


@pytest.mark.asyncio
async def test_retry_does_not_gain_newly_enabled_features_outside_its_original_scope(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["calculate"])
    item = private(client, agent, {"capability_ids": ["calculate"]})

    async def fail(_self, request):
        raise RuntimeError("Temporary provider failure for retry coverage")

    monkeypatch.setattr(DemoProvider, "complete", fail)
    response = send(client, item)
    assert response.status_code == 202, response.text
    await pump(database, settings)
    from workbench.conversations.models import ConversationExecution

    with database.transaction() as db:
        execution = db.scalar(select(ConversationExecution))
        assert execution.status == "failed"
        execution_id = execution.id
    grant(client, agent, ["calculate", "platform_guide"])
    response = client.post(
        "/api/conversation-executions/" + execution_id + "/actions", json={"action": "retry"}
    )
    assert response.status_code == 200, response.text
    with database.transaction() as db:
        snapshot = db.scalar(select(AgentRun)).snapshot
        assert snapshot["agent_config"]["capability_ids"] == ["calculate"]
        assert snapshot["capability_authorization"]["capability_ids"] == ["calculate"]
