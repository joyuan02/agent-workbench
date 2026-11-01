import pytest
from sqlalchemy import func, select

from tests.conftest import pump
from tests.test_framework import call_result, final, role
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.runtime.providers import DemoProvider


def project(client, title="课程作品"):
    response = client.post("/api/projects", json={"title": title, "background": "项目背景第一版"})
    assert response.status_code == 201, response.text
    return response.json()


def task(client, **values):
    response = client.post(
        "/api/conversations", json={"kind": "workspace", "title": "测试任务", **values}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_board_activity_order_keeps_recently_moved_tasks_visible(client):
    p = project(client)
    first = task(client, title="Earlier", project_id=p["id"])
    later = task(client, title="Later", project_id=p["id"])
    for i, stage in enumerate(["review", "prepare"]):
        response = client.post(
            f"/api/conversations/{first['id']}/stage",
            json={"stage": stage, "expected_revision": first["revision"] + i},
            headers={"Idempotency-Key": f"board-move-{i}"},
        )
        assert response.status_code == 200, response.text
    query = {"project_id": p["id"], "stage": "prepare", "limit": 1}
    old = client.get("/api/task-search", params=query).json()
    board = client.get("/api/task-search", params={**query, "sort": "activity"}).json()
    assert old["items"][0]["id"] == later["id"]
    assert board["items"][0]["id"] == first["id"] and board["total"] == 2


def test_project_tree_search_and_transactional_subtree_move(client):
    p, other = project(client), project(client, "另一个项目")
    parent = task(client, title="父任务", project_id=p["id"])
    child = task(client, title="子任务预算", parent_issue_id=parent["issue_id"])
    assert child["project_id"] == p["id"]
    cross = client.post(
        "/api/conversations",
        json={
            "kind": "workspace",
            "title": "错误跨项目",
            "project_id": other["id"],
            "parent_issue_id": parent["issue_id"],
        },
    )
    assert cross.status_code == 409
    found = client.get("/api/task-search", params={"project_id": p["id"], "q": "子任务"}).json()
    assert [r["id"] for r in found["items"]] == [child["id"]]
    assert parent["id"] in {r["id"] for r in found["ancestors"]}
    nav = client.get(f"/api/conversations/{child['id']}/navigation").json()
    assert nav["ancestors"][0]["id"] == parent["id"]
    assert (
        client.get("/api/task-search", params={"q": child["task_code"]}).json()["items"][0]["id"]
        == child["id"]
    )
    url = f"/api/conversations/{parent['id']}/project"
    payload = {"project_id": other["id"], "expected_project_id": p["id"]}
    assert client.post(url, json=payload).status_code == 409
    payload["include_children"] = True
    assert client.post(url, json=payload).json()["moved"] == 2
    updated = client.get(f"/api/conversations/{child['id']}").json()
    assert updated["project_id"] == other["id"] and updated["task_code"] == child["task_code"]
    assert updated["revision"] == child["revision"]
    assert client.post(url, json=payload).status_code == 409


def test_project_archival_and_optimistic_updates(client):
    p = project(client)
    values = {
        "title": p["title"],
        "background": "新版背景",
        "expected_revision": p["revision"],
        "archived": True,
    }
    assert client.patch("/api/projects/" + p["id"], json=values).status_code == 200
    assert client.patch("/api/projects/" + p["id"], json=values).status_code == 409
    assert (
        client.post(
            "/api/conversations",
            json={"kind": "workspace", "title": "新任务", "project_id": p["id"]},
        ).status_code
        == 409
    )


def test_background_is_opt_in_frozen_and_strict_context_excludes_it(client, database):
    p = project(client)
    plain = task(client, project_id=p["id"])
    included = task(client, project_id=p["id"], use_project_background=True)
    snapshots = []
    for item, context in [(plain, "shared"), (included, "shared"), (included, "strict")]:
        r = client.post(
            f"/api/conversations/{item['id']}/messages",
            json={"content": "保存要求", "execute": False, "context_policy": {"mode": context}},
            headers={"Idempotency-Key": f"bg-{item['id']}-{context}"},
        )
        assert r.status_code == 202, r.text
        with database.transaction() as db:
            snapshots.append(
                db.get(ConversationExecution, r.json()["id"]).inputs.get("project_background")
            )
    assert snapshots[0] is None and snapshots[2] is None
    assert snapshots[1]["content"] == "项目背景第一版"
    client.patch(
        "/api/projects/" + p["id"],
        json={"title": p["title"], "background": "变更后的背景", "expected_revision": 1},
    )
    assert snapshots[1]["revision"] == 1 and snapshots[1]["content"] == "项目背景第一版"


def test_unified_history_results_template_versions_and_idempotency(client):
    p = project(client)
    payload = {
        "title": "项目方案",
        "template_id": "project",
        "project_id": p["id"],
        "mode": "rules",
    }
    first = client.post(
        "/api/experiment-center", json=payload, headers={"Idempotency-Key": "center-one"}
    )
    assert first.status_code == 201, first.text
    record = first.json()
    assert [(r["key"], r["goal_met"]) for r in record["results"]] == [
        ("FAST", 0),
        ("DEV_TEST", 1),
        ("STEADY", 1),
    ]
    assert record["trials"][0]["missing_goals"] == [{"name": "质量", "actual": 2, "required": 6}]
    again = client.post(
        "/api/experiment-center", json=payload, headers={"Idempotency-Key": "center-one"}
    )
    assert again.json()["id"] == record["id"]
    assert (
        client.post(
            "/api/experiment-center",
            json={**payload, "title": "不同输入"},
            headers={"Idempotency-Key": "center-one"},
        ).status_code
        == 409
    )
    assert len(client.get("/api/experiment-center", params={"project_id": p["id"]}).json()) == 1
    builtin = next(
        t for t in client.get("/api/experiment-templates").json() if t["id"] == "project"
    )
    saved = client.post(
        "/api/experiment-templates",
        json={"title": "我的模板", "kind": "rules", "definition": builtin["definition"]},
    ).json()
    assert (
        client.post(
            "/api/experiment-center",
            json={"title": "模板版本", "template_id": saved["id"], "template_revision": 2},
        ).status_code
        == 409
    )
    legacy = client.post(
        "/api/scenario-comparisons",
        json={
            "title": "旧版入口",
            "cases": [builtin["definition"]["environment"]],
            "strategies": builtin["definition"]["strategies"],
        },
    )
    assert legacy.status_code == 201, legacy.text
    assert legacy.json()["id"] in {r["id"] for r in client.get("/api/experiment-center").json()}


def test_results_can_be_explicitly_linked_and_adopted_without_duplication(client):
    item = task(client)
    r = client.post(
        "/api/experiment-center", json={"title": "可引用结果", "template_id": "inventory"}
    ).json()
    url = f"/api/experiment-center/rules/{r['id']}/adopt"
    payload = {"conversation_id": item["id"], "expected_hash": r["result_hash"]}
    first = client.post(url, json=payload)
    assert first.status_code == 200, first.text
    assert client.post(url, json=payload).json()["id"] == first.json()["id"]
    assert len(client.get(f"/api/conversations/{item['id']}/experiments").json()) == 1
    assert client.post(url, json={**payload, "expected_hash": "0" * 64}).status_code == 409


@pytest.mark.asyncio
async def test_agent_trials_are_isolated_hidden_state_stays_server_side_and_baselines_match(
    client, database, settings, monkeypatch
):
    actor = role(client, capabilities=["scenario.observe", "scenario.act"])
    env = {
        "initial": {"budget": 2, "score": 0, "hidden_demand": 91827},
        "lower_bounds": {"budget": 0},
        "goals_at_least": {"score": 2},
        "max_steps": 5,
        "actions": [{"name": "act", "changes": {"budget": -1, "score": 1}}],
    }
    payload = {
        "title": "真实工具路径",
        "template_id": "custom",
        "mode": "agent",
        "cases": [env],
        "repetitions": 2,
        "positions": {"planner": {"observed_keys": ["budget", "score"], "action_names": ["act"]}},
        "strategies": [{"key": "baseline", "actions": ["act", "act"]}],
        "agent_plans": [
            {
                "key": "agent",
                "name": "参与方案",
                "bindings": [{"agent_id": actor["id"], "position": "planner"}],
            }
        ],
    }
    seen = []

    async def complete(_self, request):
        assert "hidden_demand" not in str(request) and "91827" not in str(request)
        receipts = request.get("tool_receipts", [])
        if not receipts:
            return call_result("cap_scenario_observe", {})
        current = receipts[-1]["result"]
        if current.get("state", {}).get("score", 0) < 2:
            seen.append(dict(current["state"]))
            return call_result(
                "cap_scenario_act",
                {"name": "act", "expected_revision": current["revision"]},
                f"act-{len(receipts)}",
            )
        return final("通过工具完成了目标，已核对状态。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = client.post(
        "/api/experiment-center", json=payload, headers={"Idempotency-Key": "agent-isolated"}
    )
    assert response.status_code == 201, response.text
    record = response.json()
    assert len({t["scene_id"] for t in record["trials"]}) == 2
    await pump(database, settings)
    result = client.get(f"/api/experiment-center/agent/{record['id']}").json()
    assert result["status"] == "succeeded", result
    assert result["independent_cases"] == 1 and result["results"][0]["total"] == 2
    assert result["results"][0]["goal_met"] == 2
    assert result["baseline_results"][0]["goal_met"] == 2
    assert [t["state"]["budget"] for t in result["trials"]] == [0, 0]
    assert sum(s["budget"] == 2 for s in seen) == 2


def test_agent_preflight_denial_rolls_back_all_tasks(client, database):
    actor = role(client, capabilities=[])
    with database.transaction() as db:
        before = db.scalar(select(func.count()).select_from(Conversation))
    response = client.post(
        "/api/experiment-center",
        json={
            "title": "缺少能力",
            "mode": "agent",
            "agent_plans": [
                {
                    "key": "A",
                    "name": "方案",
                    "bindings": [{"agent_id": actor["id"], "position": "planner"}],
                }
            ],
        },
    )
    assert response.status_code == 409, response.text
    with database.transaction() as db:
        assert db.scalar(select(func.count()).select_from(Conversation)) == before


def test_bulk_move_preview_detects_new_descendants_and_rolls_back(client):
    first, second = project(client), project(client, "新项目")
    parent = task(client, project_id=first["id"])
    payload = {
        "project_id": second["id"],
        "conversation_ids": [parent["id"]],
        "expected_projects": {parent["id"]: first["id"]},
        "include_children": True,
    }
    preview = client.post("/api/project-task-moves/preview", json=payload)
    assert preview.status_code == 200, preview.text
    child = task(client, parent_issue_id=parent["issue_id"])
    changed = client.post(
        "/api/project-task-moves", json={**payload, "expected_preview_hash": preview.json()["hash"]}
    )
    assert changed.status_code == 409
    assert client.get(f"/api/conversations/{parent['id']}").json()["project_id"] == first["id"]
    fresh = client.post("/api/project-task-moves/preview", json=payload).json()
    assert fresh["count"] == 2
    assert (
        client.post(
            "/api/project-task-moves", json={**payload, "expected_preview_hash": fresh["hash"]}
        ).json()["moved"]
        == 2
    )
    assert client.get(f"/api/conversations/{child['id']}").json()["project_id"] == second["id"]


def test_late_agent_preflight_failure_rolls_back_prepared_trials(client, database):
    good = role(client, capabilities=["scenario.observe", "scenario.act"])
    bad = role(client, capabilities=[])
    from workbench.projects.models import AgentExperiment
    from workbench.runtime.models import IssueRun
    from workbench.simulation.sessions import ScenarioSession

    models = [Conversation, AgentExperiment, ScenarioSession, IssueRun]
    with database.transaction() as db:
        before = [db.scalar(select(func.count()).select_from(m)) for m in models]
    payload = {
        "title": "后续方案校验失败",
        "mode": "agent",
        "agent_plans": [
            {
                "key": "good",
                "name": "已准备的方案",
                "bindings": [{"agent_id": good["id"], "position": "planner"}],
            },
            {
                "key": "bad",
                "name": "缺权限方案",
                "bindings": [{"agent_id": bad["id"], "position": "planner"}],
            },
        ],
    }
    response = client.post("/api/experiment-center", json=payload)
    assert response.status_code == 409, response.text
    with database.transaction() as db:
        assert [db.scalar(select(func.count()).select_from(m)) for m in models] == before


def test_search_handles_paging_execution_filters_and_oversized_codes(client):
    p = project(client)
    for index in range(4):
        task(client, title=f"分页任务{index}", project_id=p["id"])
    first = client.get("/api/task-search", params={"project_id": p["id"], "limit": 2}).json()
    second = client.get(
        "/api/task-search", params={"project_id": p["id"], "limit": 2, "offset": 2}
    ).json()
    assert first["total"] == 4
    assert not {r["id"] for r in first["items"]} & {r["id"] for r in second["items"]}
    assert client.get("/api/task-search", params={"q": "MAC-" + "9" * 150}).status_code == 200
    assert (
        client.get(
            "/api/task-search", params={"project_id": p["id"], "execution_status": "running"}
        ).json()["total"]
        == 0
    )
