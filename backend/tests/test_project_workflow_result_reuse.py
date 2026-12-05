from copy import deepcopy

from sqlalchemy import func, select

from tests.test_project_workflow_impact import complete, edit_flow, material, plans
from tests.test_project_workflows import create_flow, find_node, post, preflight, wait_until
from workbench.conversations.models import ConversationExecution
from workbench.project_workflows.models import NodeRun, NodeSubmission, ProjectWorkflowRun


async def make_baseline(client, database, settings):
    flow, _ = create_flow(client)
    source = post(
        client,
        "/conversations",
        {"kind": "workspace", "title": "独立核算资料", "project_id": flow["project_id"]},
        "source-task",
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    materials = material(client, source_id, "独立分支固定费用为 60 元")
    definition = deepcopy(flow["definition"])
    definition["sources"].append({"key": "fixed_cost", "kind": "material"})
    evidence = next(step for step in definition["nodes"] if step["key"] == "evidence")
    evidence.update(depends_on=[], inputs={"ledger": {"source_key": "fixed_cost"}})
    flow = edit_flow(client, flow, definition)
    path, body = preflight(client, flow, static_bindings={"fixed_cost": materials})
    response = post(client, path, body, "original")
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    await complete(client, database, settings, run_id)
    run = client.get(f"/api/project-workflow-runs/{run_id}").json()
    assert run["status"] == "completed", run
    return flow, run, source_id


def preview_change(client, flow, baseline_id):
    prefix = f"/project-workflows/{flow['id']}"
    request = {
        "expected_revision": flow["draft_revision"],
        "change_review": {
            "baseline_run_id": baseline_id,
            "strategy": "affected_only",
            "force_rerun_node_keys": ["draft"],
        },
    }
    response = post(client, prefix + "/run-preview", request, "preview-affected")
    assert response.status_code == 200 and response.json()["valid"], response.text
    preview = response.json()
    assert preview["change_plan"]["execution_mode"] == "affected_only"
    assert plans(preview)["evidence"]["execution"] == "reuse", preview
    assert all(
        row["execution"] == "run" for key, row in plans(preview).items() if key != "evidence"
    ), preview
    return prefix + "/runs", {**request, "preview_hash": preview["preview_hash"]}


def decision_data(run):
    artifact = find_node(run, "revision")["output"]
    return {
        "expected_revision": find_node(run, "accept")["revision"],
        "artifact_id": artifact["id"],
        "expected_hash": artifact["content_hash"],
        "action": "approve",
    }


async def test_reused_step_retains_original_lineage_and_has_no_new_execution(
    client, database, settings
):
    flow, baseline, _ = await make_baseline(client, database, settings)
    source = find_node(baseline, "evidence")
    prior_run = baseline["id"]
    for hop in range(2):
        path, body = preview_change(client, flow, prior_run)
        response = post(client, path, body, f"affected-{hop}")
        assert response.status_code == 202, response.text
        assert post(client, path, body, f"affected-{hop}").json() == response.json()
        run_id = response.json()["run_id"]
        route = f"/project-workflow-runs/{run_id}"
        run = await wait_until(
            client,
            database,
            settings,
            run_id,
            lambda value: find_node(value, "accept")["status"] == "awaiting_review",
        )
        reused = find_node(run, "evidence")
        assert reused["execution_id"] is None
        assert reused["reused_from"]["run_id"] == baseline["id"]
        assert reused["output"]["id"] == source["output"]["id"]
        assert reused["inputs"][0]["id"] == source["inputs"][0]["id"]
        revision_step = find_node(run, "revision")
        assert revision_step["output"]["id"] != find_node(baseline, "revision")["output"]["id"]
        assert source["output"]["id"] in {item["artifact_id"] for item in revision_step["inputs"]}
        assert find_node(run, "accept")["submission"] is None
        usage = client.get("/api" + route + "/usage").json()
        outcome = next(row for row in usage["nodes"] if row["node_key"] == "evidence")
        assert outcome["reused"] and outcome["attempts"] == 0
        assert outcome["tokens"]["input_tokens"]["value"] is None
        assert usage["totals"]["reused_steps"] == 1
        with database.transaction() as db:
            row = db.scalar(select(NodeRun).filter_by(run_id=run_id, node_key="evidence"))
            assert row.planned_execution_id is None
            origin = db.get(NodeRun, row.reused_from_node_run_id)
            assert origin.run_id == baseline["id"] and origin.execution_id == source["execution_id"]
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(ConversationExecution)
                    .where(ConversationExecution.conversation_id == origin.conversation_id)
                )
                == 1
            )
        decision = post(
            client, route + "/nodes/accept/decision", decision_data(run), f"new-accept-{hop}"
        )
        assert decision.status_code == 200 and decision.json()["run_status"] == "completed", (
            decision.text
        )
        prior_run = run_id
    persisted = client.get(f"/api/project-workflow-runs/{baseline['id']}").json()
    assert persisted == baseline


async def test_revoked_reuse_source_invalidates_preview_and_blocks_dispatch_and_acceptance(
    client, database, settings
):
    flow, baseline, source = await make_baseline(client, database, settings)
    other = post(client, "/projects", {"title": "已撤出来源"}, "other").json()["id"]
    current = flow["project_id"]

    def move(from_project, to_project):
        response = post(
            client,
            f"/conversations/{source}/project",
            {"project_id": to_project, "expected_project_id": from_project},
            "move-source",
        )
        assert response.status_code == 200, response.text

    path, body = preview_change(client, flow, baseline["id"])
    move(current, other)
    stale = post(client, path, body, "invalidated-start")
    assert stale.status_code == 409 and stale.json()["code"] == "preview_stale", stale.text
    with database.transaction() as db:
        assert db.scalar(select(func.count()).select_from(ProjectWorkflowRun)) == 1

    move(other, current)
    path, body = preview_change(client, flow, baseline["id"])
    response = post(client, path, body, "start-affected")
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    route = f"/project-workflow-runs/{run_id}"
    move(current, other)
    blocked = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "revision")["status"] == "blocked",
    )
    step = find_node(blocked, "revision")
    assert step["reason"]["code"] == "reuse_source_changed", step
    assert step["execution_id"] is None
    move(other, current)
    recheck = post(
        client,
        route + "/commands",
        {
            "action": "recheck_blocked_node",
            "node_key": "revision",
            "expected_revision": step["revision"],
        },
        "recheck-with-access",
    )
    assert recheck.status_code == 200, recheck.text
    waiting = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    move(current, other)
    denied = post(
        client, route + "/nodes/accept/decision", decision_data(waiting), "revoked-accept"
    )
    assert denied.status_code in (403, 409) and denied.json()["code"] == "reuse_source_changed", (
        denied.text
    )
    with database.transaction() as db:
        gate = db.scalar(select(NodeRun).filter_by(run_id=run_id, node_key="accept"))
        assert db.scalar(select(NodeSubmission).filter_by(node_run_id=gate.id)) is None
