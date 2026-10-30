import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from tests.test_scoped_resources import associate, task
from workbench.capabilities.models import CapabilityOperation
from workbench.common import new_id, now
from workbench.conversations.models import Conversation
from workbench.issues.models import Issue
from workbench.resources.models import DiagnosticCase
from workbench.runtime.models import IssueRun, RunStep
from workbench.runtime.providers import DemoProvider


def nav(destination, expected="applied"):
    return "cap_platform_navigate", {"destination": destination}, expected


def listed(client, run_id):
    response = client.get("/api/capability-operations", params={"run_id": run_id})
    assert response.status_code == 200, response.text
    return response.json()


def resolve(client, operation, card_id="destination"):
    return client.get(f"/api/capability-operations/{operation['id']}/navigation/{card_id}")


async def run_calls(
    client, database, settings, monkeypatch, calls, *, agent=None, source=None, case_ids=None
):
    if agent is None:
        agent = role(client, "任意用户新建导航角色", ["platform_navigate"])
        grant(client, agent, ["platform_navigate"])
    source = source or private(client, agent)
    completed = []

    async def complete(_self, request):
        index = len(request.get("tool_receipts", []))
        if index:
            name, _arguments, expected = calls[index - 1]
            result = json.loads(request["messages"][-1]["content"])
            assert result.get("operation_status", result.get("status")) == expected, result
            if name == "cap_platform_navigate" and expected == "applied":
                assert len(result["navigation_cards"]) == 1
                card = result["navigation_cards"][0]
                assert set(card) == {"id", "title", "description"}
                assert card["id"] == "destination" and card["title"] and card["description"]
            elif expected == "denied":
                assert not result.get("navigation_cards")
            completed.append(index)
        if index == len(calls):
            return final("导航目标已按实际授权校验；仅打开对应位置，不修改配置或启动任务。")
        name, arguments, _expected = calls[index]
        if callable(arguments):
            arguments = arguments(request)
        return call_result(name, arguments, "navigation-" + str(index))

    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = send(client, source, case_ids=case_ids or [])
    assert response.status_code == 202, response.text
    await pump(database, settings)
    assert completed == list(range(1, len(calls) + 1))
    with database.transaction() as session:
        run = session.scalar(select(IssueRun).where(IssueRun.conversation_id == source["id"]))
        assert run.status == "succeeded", run.error
        run_id = run.id
    return agent, source, run_id, listed(client, run_id)


@pytest.mark.asyncio
async def test_navigation_generates_and_resolves_page_current_step_and_own_configuration(
    client,
    database,
    settings,
    monkeypatch,
):
    calls = [
        nav({"kind": "page", "page": "skills"}),
        nav({"kind": "task"}),
        nav({"kind": "configuration", "section": "permissions"}),
        nav({"kind": "configuration", "section": "capabilities", "capability_id": "calculate"}),
    ]
    agent, source, run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        calls,
    )
    assert len(operations) == 4
    for operation in operations:
        assert operation["status"] == "applied"
        assert len(operation["navigation_cards"]) == 1
        # The list exposes server-generated metadata; the click resolves a validated destination.
        assert set(operation["navigation_cards"][0]) == {"id", "title", "description"}
    assert resolve(client, operations[0]).json() == {
        "destination": {"kind": "page", "page": "skills"},
    }
    current = resolve(client, operations[1]).json()["destination"]
    assert current == {
        "kind": "task",
        "conversation_id": source["id"],
        "conversation_kind": "private",
        "run_id": run_id,
        "step_id": operations[1]["step_id"],
    }
    assert resolve(client, operations[2]).json() == {
        "destination": {"kind": "configuration", "section": "permissions", "agent_id": agent["id"]},
    }
    assert resolve(client, operations[3]).json() == {
        "destination": {
            "kind": "configuration",
            "section": "capabilities",
            "capability_id": "calculate",
        },
    }
    assert resolve(client, operations[0], "arbitrary-card").status_code == 404
    with database.transaction() as session:
        assert session.get(Conversation, source["id"]).stage == source["stage"]
        assert session.get(IssueRun, run_id).status == "succeeded"
        assert len(list(session.scalars(select(IssueRun)))) == 1


@pytest.mark.asyncio
async def test_navigation_rejects_unknown_pages_paths_extra_fields_and_arbitrary_task_selectors(
    client,
    database,
    settings,
    monkeypatch,
):
    foreign = new_id()
    calls = [
        nav({"kind": "page", "page": "https://example.com"}, "denied"),
        nav({"kind": "page", "page": "skills", "path": "/api/secrets"}, "denied"),
        nav({"kind": "task", "conversation_id": foreign}, "denied"),
        nav({"kind": "task", "run_id": foreign}, "denied"),
        nav({"kind": "task", "step_id": "not-a-uuid"}, "denied"),
        nav({"kind": "configuration", "section": "permissions", "agent_id": foreign}, "denied"),
        nav(
            {
                "kind": "configuration",
                "section": "capabilities",
                "capability_id": "missing_provider",
            },
            "denied",
        ),
        nav({"kind": "path", "path": "file:///secret"}, "denied"),
        (
            "cap_platform_navigate",
            {
                "destination": {"kind": "page", "page": "skills"},
                "url": "javascript:alert(1)",
            },
            "denied",
        ),
    ]
    _agent, _source, _run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        calls,
    )
    assert all(not operation["navigation_cards"] for operation in operations)
    assert all(operation["status"] == "denied" for operation in operations)


@pytest.mark.asyncio
async def test_task_navigation_requires_a_bound_case_with_summary_scope(
    client,
    database,
    settings,
    monkeypatch,
):
    agent = role(client, capabilities=["platform_navigate"])
    grant(client, agent, ["platform_navigate"])
    source, target = private(client, agent), task(client, agent)
    unbound = associate(client, source, agent, target)
    events_only = associate(client, source, agent, target, categories=["events"])
    _agent, _source, _run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        [
            nav({"kind": "task", "case_id": unbound["id"]}, "denied"),
            nav({"kind": "task", "case_id": events_only["id"]}, "denied"),
        ],
        agent=agent,
        source=source,
        case_ids=[events_only["id"]],
    )
    assert len(operations) == 2
    assert all(not operation["navigation_cards"] for operation in operations)
    with database.transaction() as session:
        assert session.get(Conversation, target["id"]).stage == "prepare"
        assert not session.scalar(select(IssueRun).where(IssueRun.conversation_id == target["id"]))
        assert session.get(DiagnosticCase, unbound["id"]).used_reads == 0
        assert session.get(DiagnosticCase, events_only["id"]).used_reads == 0


@pytest.mark.asyncio
async def test_task_navigation_enforces_granted_step_scope_and_target_run_ownership(
    client,
    database,
    settings,
    monkeypatch,
):
    agent = role(client, capabilities=["platform_navigate"])
    grant(client, agent, ["platform_navigate"])
    target_response = client.post(
        "/api/conversations",
        json={
            "title": "仅允许定位特定步骤",
            "owner_agent_id": agent["id"],
            "description": "各自提交完整成果与验证边界。",
            "run_settings": {
                "steps": [
                    {
                        "key": key,
                        "agent_id": agent["id"],
                        "instruction": key,
                        "context_policy": {"mode": "strict"},
                    }
                    for key in ("allowed", "excluded")
                ]
            },
        },
    )
    assert target_response.status_code == 201, target_response.text
    target = target_response.json()

    async def finish_target(_self, _request):
        return final()

    monkeypatch.setattr(DemoProvider, "complete", finish_target)
    started = client.post(
        f"/api/conversations/{target['id']}/stage",
        json={
            "stage": "running",
            "expected_revision": target["revision"],
        },
        headers={"Idempotency-Key": "navigation-target"},
    )
    assert started.status_code == 200, started.text
    await pump(database, settings)
    with database.transaction() as session:
        target_run = session.scalar(
            select(IssueRun).where(IssueRun.conversation_id == target["id"])
        )
        target_run_id = target_run.id
        steps = {
            step.key: step.id
            for step in session.scalars(
                select(RunStep).where(RunStep.issue_run_id == target_run.id),
            )
        }
        target_stage = session.get(Conversation, target["id"]).stage
    source = private(client, agent)
    scoped = associate(
        client, source, agent, target, target_run_id=target_run_id, step_ids=[steps["allowed"]]
    )
    all_steps = associate(client, source, agent, target, target_run_id=target_run_id)

    def wrong_run_step(_request):
        with database.transaction() as session:
            own_step = session.scalar(
                select(RunStep)
                .join(IssueRun)
                .where(
                    IssueRun.conversation_id == source["id"],
                )
            )
            return {
                "destination": {"kind": "task", "case_id": all_steps["id"], "step_id": own_step.id}
            }

    _agent, _source, _run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        [
            nav({"kind": "task", "case_id": scoped["id"], "step_id": steps["allowed"]}),
            nav({"kind": "task", "case_id": scoped["id"], "step_id": steps["excluded"]}, "denied"),
            ("cap_platform_navigate", wrong_run_step, "denied"),
            nav({"kind": "task", "step_id": steps["excluded"]}, "denied"),
        ],
        agent=agent,
        source=source,
        case_ids=[scoped["id"], all_steps["id"]],
    )
    assert len(operations) == 4
    assert resolve(client, operations[0]).json() == {
        "destination": {
            "kind": "task",
            "conversation_id": target["id"],
            "conversation_kind": "workspace",
            "run_id": target_run_id,
            "step_id": steps["allowed"],
        }
    }
    assert all(not operation["navigation_cards"] for operation in operations[1:])
    with database.transaction() as session:
        assert session.get(Conversation, target["id"]).stage == target_stage
        assert session.get(IssueRun, target_run_id).status == "succeeded"
        assert session.get(DiagnosticCase, scoped["id"]).used_reads == 0


@pytest.mark.parametrize("change", ["revoke", "expire", "delete_target"])
@pytest.mark.asyncio
async def test_navigation_click_rechecks_case_and_target_after_card_was_created(
    client,
    database,
    settings,
    monkeypatch,
    change,
):
    agent = role(client, capabilities=["platform_navigate"])
    grant(client, agent, ["platform_navigate"])
    source, target = private(client, agent), task(client, agent)
    case = associate(client, source, agent, target)
    _agent, _source, run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        [nav({"kind": "task", "case_id": case["id"]})],
        agent=agent,
        source=source,
        case_ids=[case["id"]],
    )
    assert resolve(client, operations[0]).status_code == 200
    with database.transaction() as session:
        row = session.get(DiagnosticCase, case["id"])
        if change == "revoke":
            row.revoked_at = now()
        elif change == "expire":
            row.expires_at = now() - 1
        else:
            item = session.get(Conversation, target["id"])
            session.get(Issue, item.issue_id).deleted_at = now()
    assert resolve(client, operations[0]).status_code in (403, 409)
    assert listed(client, run_id)[0]["navigation_cards"] == []


@pytest.mark.parametrize("change", ["revoke_policy", "disable_capability"])
@pytest.mark.asyncio
async def test_navigation_click_rechecks_current_policy_and_global_capability_switch(
    client,
    database,
    settings,
    monkeypatch,
    change,
):
    agent, _source, run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        [nav({"kind": "page", "page": "permissions"})],
    )
    assert resolve(client, operations[0]).status_code == 200
    if change == "revoke_policy":
        grant(client, agent, [])
    else:
        capability = next(
            item
            for item in client.get("/api/capabilities").json()
            if item["id"] == "platform_navigate"
        )
        response = client.patch(
            "/api/capabilities/platform_navigate",
            json={
                "enabled": False,
                "expected_revision": capability["revision"],
            },
        )
        assert response.status_code == 200, response.text
    assert resolve(client, operations[0]).status_code == 403
    assert listed(client, run_id)[0]["navigation_cards"] == []


@pytest.mark.asyncio
async def test_only_applied_navigation_operations_can_expose_cards_or_resolve(
    client,
    database,
    settings,
    monkeypatch,
):
    agent = role(client, capabilities=["platform_navigate", "calculate"])
    grant(client, agent, ["platform_navigate", "calculate"])
    _agent, _source, run_id, operations = await run_calls(
        client,
        database,
        settings,
        monkeypatch,
        [
            nav({"kind": "page", "page": "skills"}),
            ("cap_calculate", {"expression": "6 * 7"}, "applied"),
        ],
        agent=agent,
    )
    assert len(operations[0]["navigation_cards"]) == 1
    assert operations[1]["navigation_cards"] == []
    forged = {
        "navigation_cards": [
            {
                "id": "destination",
                "title": "伪造入口",
                "description": "伪造说明",
                "destination": {"kind": "page", "page": "permissions"},
            }
        ]
    }
    with database.transaction() as session:
        original = session.get(CapabilityOperation, operations[0]["id"])
        original.result = {**original.result, **forged}
        calculator = session.get(CapabilityOperation, operations[1]["id"])
        calculator.result = {**calculator.result, **forged}
    regenerated = listed(client, run_id)
    assert regenerated[0]["navigation_cards"][0]["title"] != "伪造入口"
    assert regenerated[1]["navigation_cards"] == []
    assert resolve(client, operations[0]).json() == {
        "destination": {"kind": "page", "page": "skills"},
    }
    with database.transaction() as session:
        session.get(CapabilityOperation, operations[0]["id"]).status = "denied"
    assert all(operation["navigation_cards"] == [] for operation in listed(client, run_id))
    assert resolve(client, operations[0]).status_code == 404
    assert resolve(client, operations[1]).status_code == 404
    with database.transaction() as session:
        original = session.get(CapabilityOperation, operations[0]["id"])
        original.status = "applied"
        original.arguments = {"destination": {"kind": "page", "page": "skills", "path": "/secrets"}}
    assert all(operation["navigation_cards"] == [] for operation in listed(client, run_id))
    assert resolve(client, operations[0]).status_code == 403
