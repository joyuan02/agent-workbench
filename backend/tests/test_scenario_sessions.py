import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.models import CapabilityOperation
from workbench.runtime.models import StepAttempt
from workbench.runtime.providers import DemoProvider


def definition():
    return {
        "title": "分离观察测试",
        "environment": {
            "initial": {"budget": 2, "score": 0, "hidden_demand": 91827},
            "lower_bounds": {"budget": 0},
            "goals_at_least": {"score": 2},
            "actions": [
                {"name": "act", "changes": {"budget": -1, "score": 1}},
                {"name": "admin", "changes": {"score": 50}},
            ],
            "max_steps": 4,
        },
        "positions": {
            "any_position": {"observed_keys": ["budget", "score"], "action_names": ["act"]}
        },
    }


@pytest.mark.asyncio
async def test_arbitrary_role_observes_only_position_and_applies_versioned_actions(
    client, database, settings, monkeypatch
):
    scene = client.post("/api/scenarios", json=definition()).json()
    agent = role(client, capabilities=["scenario.observe", "scenario.act"])
    grant(client, agent, ["scenario.observe", "scenario.act"])
    item = private(client, agent)
    requests = []

    async def complete(_self, request):
        requests.append(request)
        assert "hidden_demand" not in str(request) and "91827" not in str(request)
        receipts = request.get("tool_receipts", [])
        if not receipts:
            return call_result("cap_scenario_observe", {})
        if len(receipts) == 1:
            assert receipts[-1]["result"]["state"] == {"budget": 2, "score": 0}
            return call_result(
                "cap_scenario_act", {"name": "act", "expected_revision": 1}, "call-2"
            )
        if len(receipts) == 2:
            return call_result(
                "cap_scenario_act", {"name": "act", "expected_revision": 1}, "call-3"
            )
        if len(receipts) == 3:
            assert receipts[-1]["result"]["status"] == "denied"
            return call_result(
                "cap_scenario_act", {"name": "admin", "expected_revision": 2}, "call-4"
            )
        assert receipts[-1]["result"]["code"] == "scenario_action"
        return final("已执行一次合法动作，过期版本和越权动作被阻止。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = send(
        client,
        item,
        scenario={"session_id": scene["id"], "bindings": {agent["id"]: "any_position"}},
    )
    assert response.status_code == 202, response.text
    await pump(database, settings)
    result = client.get("/api/scenarios/" + scene["id"]).json()
    assert result["state"]["score"] == 1 and result["revision"] == 2 and len(result["trace"]) == 1
    assert len(requests) == 5
    with database.transaction() as db:
        assert len(list(db.scalars(select(CapabilityOperation)))) == 4
        assert all(
            "hidden_demand" not in json.dumps(a.request) for a in db.scalars(select(StepAttempt))
        )


def test_paired_comparison_uses_same_rule_cases_and_records_denominators(client):
    data = {
        "title": "两个策略",
        "cases": [definition()["environment"]],
        "strategies": [
            {"key": "enough", "actions": ["act", "act"]},
            {"key": "overflow", "actions": ["act", "act", "act"]},
        ],
        "repetitions": 2,
    }
    response = client.post("/api/scenario-comparisons", json=data)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["deterministic"]
    assert [(r["goal_met"], r["legal"], r["total"]) for r in result["results"]] == [
        (2, 2, 2),
        (0, 0, 2),
    ]
    assert result["results"][1]["cases"][0]["trajectory"][-1]["status"] == "constraint_violation"
    assert len(client.get("/api/scenario-comparisons").json()) == 1


def test_scenario_definition_rejects_unknown_observations(client):
    data = definition()
    data["positions"]["any_position"]["observed_keys"] = ["not_in_environment"]
    assert client.post("/api/scenarios", json=data).status_code == 422
