from copy import deepcopy

from tests.test_project_workflows import create_flow, find_node, post, preflight, wait_until
from workbench.common import fingerprint, new_id, now
from workbench.conversations.models import Conversation
from workbench.issues.models import Issue
from workbench.project_workflows.models import ProjectWorkflow, ProjectWorkflowRun
from workbench.runtime.providers import ModelResult


def compare(client, after, before):
    return client.get(f"/api/project-workflow-runs/{after}/comparison", params={"against": before})


async def ended_run(client, database, settings, flow, key, **extra):
    decision_action = extra.pop("action", "approve")
    path, body = preflight(client, flow, **extra)
    started = post(client, path, body, key)
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    node = find_node(run, "accept")
    artifact = find_node(run, "revision")["output"]
    decision = {
        "expected_revision": node["revision"],
        "artifact_id": artifact["id"],
        "expected_hash": artifact["content_hash"],
        "action": decision_action,
    }
    if decision_action == "request_changes":
        decision.update(note="退回原文仅本人可见-5462", target_node_key="revision")
    sent = post(
        client,
        f"/project-workflow-runs/{run_id}/nodes/accept/decision",
        decision,
        key + "-decision",
    )
    assert sent.status_code == 200, sent.text
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: value["finished_at"] is not None,
    )
    return run


async def test_ended_run_comparison_matches_real_production_and_decision_records(
    client,
    database,
    settings,
    monkeypatch,
):
    async def complete(self, request):
        return ModelResult("成果正文只在原任务显示，不附到比较报告。样本-5462", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    flow, _ = create_flow(client)
    before = await ended_run(client, database, settings, flow, "first", action="request_changes")
    after = await ended_run(
        client, database, settings, flow, "second", predecessor_run_id=before["id"]
    )
    response = compare(client, after["id"], before["id"])
    assert response.status_code == 200, response.text
    comparison = response.json()
    assert comparison["before"]["id"] == before["id"]
    assert comparison["after"]["id"] == after["id"]
    draft = next(step for step in comparison["steps"] if step["key"] == "draft")
    draft_id = find_node(before, "draft")["output"]["id"]
    assert draft["after"]["producer"] == draft["after"]["role"]
    assert draft["after"]["role"]["agent_version_id"] == flow["role_bindings"]["author"]
    assert draft["before"]["outputs"][0]["id"] == draft_id
    assert draft["output_content_change"] == "same"
    assert "outputs" in draft["changed_fields"]
    review = next(step for step in comparison["steps"] if step["key"] == "review")
    assert review["before"]["inputs"][0]["id"] == draft_id
    assert review["before"]["inputs"][0]["version"] == 1
    gate = next(step for step in comparison["steps"] if step["key"] == "accept")
    assert gate["before"]["decision"]["action"] == "request_changes"
    assert gate["before"]["decision"]["reason_recorded"]
    assert gate["after"]["decision"]["action"] == "approve"
    assert "decision" in gate["changed_fields"]
    assert "退回原文仅本人可见" not in response.text
    assert "成果正文只在原任务显示" not in response.text
    assert "instructions" not in response.text
    assert compare(client, before["id"], after["id"]).json()["before"] == comparison["after"]
    assert compare(client, after["id"], before["id"]).json() == comparison

    with database.transaction() as db:
        # Existing rows only. Scope is checked against current tasks, including historical pins.
        task = db.get(Conversation, flow["mapping"]["draft"])
        db.get(Issue, task.issue_id).deleted_at = now()
    redacted = compare(client, after["id"], before["id"])
    assert redacted.status_code == 200, redacted.text
    draft = next(step for step in redacted.json()["steps"] if step["key"] == "draft")
    review = next(step for step in redacted.json()["steps"] if step["key"] == "review")
    assert draft["before"]["unavailable"] == ["scope"] and draft["before"]["outputs"] == []
    assert draft["before"]["conversation_id"] is None and draft["before"]["role"] is None
    assert "inputs" in review["before"]["unavailable"]
    assert review["before"]["inputs"][0]["id"] is None and draft_id not in redacted.text


def test_legacy_end_state_reports_missing_and_rejects_other_flows_or_active_runs(client, database):
    flow, _ = create_flow(client)
    with database.transaction() as db:
        legacy = {
            "definition": {"nodes": [{"key": "draft", "kind": "agent", "title": "早期记录"}]},
            "nodes": {"draft": {"conversation_id": flow["mapping"]["draft"]}},
        }
        ended = [
            ProjectWorkflowRun(
                project_workflow_id=flow["id"],
                status="completed",
                finished_at=now(),
                snapshot=deepcopy(legacy),
                snapshot_hash=fingerprint(legacy),
            )
            for _ in range(2)
        ]
        active = ProjectWorkflowRun(
            project_workflow_id=flow["id"],
            status="running",
            snapshot=deepcopy(legacy),
            snapshot_hash=fingerprint(legacy),
        )
        alternate = ProjectWorkflow(
            project_id=flow["project_id"],
            title="另一个工作流",
            definition={},
            mapping={},
            role_bindings={},
        )
        db.add(alternate)
        db.flush()
        foreign = ProjectWorkflowRun(
            project_workflow_id=alternate.id,
            status="completed",
            finished_at=now(),
            snapshot=deepcopy(legacy),
            snapshot_hash=fingerprint(legacy),
        )
        db.add_all([*ended, active, foreign])
        db.flush()
        before, after = (row.id for row in ended)
        active_id, foreign_id = active.id, foreign.id

    response = compare(client, after, before)
    assert response.status_code == 200, response.text
    [step] = response.json()["steps"]
    assert step["change"] == "unknown"
    assert step["output_content_change"] == "unknown"
    assert set(step["before"]["unavailable"]) == {"node", "role"}
    assert step["before"]["execution_id"] is None
    assert compare(client, active_id, before).status_code == 409
    assert compare(client, before, before).status_code == 409
    assert compare(client, before, foreign_id).status_code == 404
    assert compare(client, before, new_id()).status_code == 404
