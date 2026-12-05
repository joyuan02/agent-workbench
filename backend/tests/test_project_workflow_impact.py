from copy import deepcopy

import pytest
from sqlalchemy import func, select

from tests.test_project_workflows import create_flow, find_node, post, wait_until
from workbench.common import new_id
from workbench.errors import DomainError
from workbench.issues.models import GraphRevision
from workbench.project_workflows import impact
from workbench.project_workflows.models import NodeRun, ProjectWorkflowRun
from workbench.project_workflows.schemas import ChangeReview, Definition


def edit_flow(client, flow, definition):
    response = client.put(
        "/api/project-workflows/" + flow["id"],
        json={
            "title": flow["title"],
            "expected_revision": flow["draft_revision"],
            "definition": definition,
            "role_bindings": flow["role_bindings"],
            "mapping": flow["mapping"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def material(client, conversation_id, content):
    response = post(
        client,
        f"/conversations/{conversation_id}/materials",
        {"name": "现场容量", "content": content},
        new_id(),
    )
    assert response.status_code == 201, response.text
    return {"kind": "material", "id": response.json()["id"]}


def plans(preview):
    return {row["key"]: row for row in preview["change_plan"]["nodes"]}


async def complete(client, database, settings, run_id):
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    decision = post(
        client,
        f"/project-workflow-runs/{run_id}/nodes/accept/decision",
        {
            "expected_revision": find_node(run, "accept")["revision"],
            "artifact_id": find_node(run, "revision")["output"]["id"],
            "expected_hash": find_node(run, "revision")["output"]["content_hash"],
            "action": "approve",
        },
        "approve-" + run_id,
    )
    assert decision.status_code == 200, decision.text
    return run


async def test_change_preview_inherits_exact_sources_and_does_not_reuse_executions(
    client, database, settings
):
    flow, _agents = create_flow(client)
    definition = deepcopy(flow["definition"])
    definition["sources"].append({"key": "staff", "kind": "material"})
    for node in definition["nodes"]:
        if node["key"] == "draft":
            node["inputs"]["staff"] = {"source_key": "staff"}
        if node["key"] == "review":
            node.update(depends_on=[], inputs={})
    flow = edit_flow(client, flow, definition)
    original = material(client, flow["mapping"]["draft"], "值班3人")
    replacement = material(client, flow["mapping"]["draft"], "值班2人")
    prefix = "/project-workflows/" + flow["id"]
    data = {
        "expected_revision": flow["draft_revision"],
        "static_bindings": {"staff": original},
    }
    start_preview = post(client, prefix + "/run-preview", data, "normal-preview")
    assert start_preview.json()["valid"], start_preview.text
    baseline_response = post(
        client,
        prefix + "/runs",
        {**data, "preview_hash": start_preview.json()["preview_hash"]},
        "normal-run",
    )
    assert baseline_response.status_code == 202, baseline_response.text
    baseline = baseline_response.json()["run_id"]
    original_run = await complete(client, database, settings, baseline)
    with database.transaction() as db:
        before = deepcopy(db.get(ProjectWorkflowRun, baseline).snapshot)
        rev_before = db.get(GraphRevision, 1).revision

    review_request = {
        "expected_revision": flow["draft_revision"],
        "change_review": {"baseline_run_id": baseline},
    }
    inherited = post(client, prefix + "/run-preview", review_request, "inherited").json()
    assert inherited["valid"], inherited
    assert inherited["change_plan"]["inherited_source_keys"] == ["staff"]
    assert plans(inherited)["draft"]["status"] == "unchanged"
    assert plans(inherited)["accept"]["status"] == "needs_confirmation"
    assert (
        post(client, prefix + "/run-preview", review_request, "repeat-preview").json()[
            "preview_hash"
        ]
        == inherited["preview_hash"]
    )

    change = {**review_request, "static_bindings": {"staff": replacement}}
    changed = post(client, prefix + "/run-preview", change, "changed").json()
    assert changed["valid"], changed
    affected = plans(changed)
    assert affected["review"]["status"] == "unchanged"
    assert affected["draft"]["reasons"][0]["code"] == "static_input_changed"
    assert affected["evidence"]["reasons"][0]["upstream_node_key"] == "draft"
    assert affected["revision"]["status"] == "rerun"
    assert changed["change_plan"]["inherited_source_keys"] == []
    with database.transaction() as db:
        assert db.get(ProjectWorkflowRun, baseline).snapshot == before
        assert db.get(GraphRevision, 1).revision == rev_before
        assert db.scalar(select(func.count()).select_from(ProjectWorkflowRun)) == 1

    request_with_wrong_hash = {**change, "preview_hash": inherited["preview_hash"]}
    assert post(client, prefix + "/runs", request_with_wrong_hash, "stale").status_code == 409
    started = post(
        client, prefix + "/runs", {**change, "preview_hash": changed["preview_hash"]}, "changes"
    )
    assert started.status_code == 202, started.text
    new_run_id = started.json()["run_id"]
    new_run = await complete(client, database, settings, new_run_id)
    assert (
        find_node(new_run, "review")["execution_id"]
        != find_node(original_run, "review")["execution_id"]
    )
    with database.transaction() as db:
        row = db.get(ProjectWorkflowRun, new_run_id)
        assert row.snapshot["change_plan"] == changed["change_plan"]
        assert row.snapshot["nodes"]["draft"]["static"]["staff"]["id"] == replacement["id"]
        assert row.predecessor_run_id is None
        assert db.get(ProjectWorkflowRun, baseline).snapshot == before
        assert all(
            node.reservation_released_at is not None
            for node in db.scalars(select(NodeRun).where(NodeRun.run_id == new_run_id))
        )


def test_inheritance_keeps_representation_and_discards_display_metadata():
    definition = Definition.model_validate(
        {
            "sources": [{"key": "report", "kind": "attachment"}],
            "nodes": [
                {
                    "key": "files",
                    "title": "材料",
                    "kind": "agent",
                    "inputs": {"report": {"source_key": "report"}},
                }
            ],
        }
    )
    ref = {
        "kind": "attachment",
        "id": new_id(),
        "version": 3,
        "version_id": new_id(),
        "representation_id": new_id(),
        "sha256": "a" * 64,
        "representation_sha256": "b" * 64,
        "selector": {"pages": [2]},
        "include_images": True,
        "name": "旧名称",
    }
    baseline = {
        "definition": definition.model_dump(),
        "nodes": {"files": {"static": {"report": ref}}},
    }
    merged, inherited = impact.inherit_static_bindings(baseline, definition, {})
    binding = merged["report"]
    assert binding.version == ref["version_id"]
    assert binding.scope == {
        "representation_id": ref["representation_id"],
        "selector": {"pages": [2]},
        "include_images": True,
    }
    impact.check_inherited(
        definition.nodes[0], {"static": {"report": {**ref, "name": "新名称"}}}, inherited
    )
    with pytest.raises(DomainError, match="基线冻结资料"):
        impact.check_inherited(
            definition.nodes[0],
            {"static": {"report": {**ref, "representation_id": new_id()}}},
            inherited,
        )


def test_plan_represents_added_removed_forced_and_unknown_nodes():
    def agent(key, depends=None):
        return {
            "key": key,
            "kind": "agent",
            "title": key,
            "instruction": "保持",
            "depends_on": depends or [],
        }

    baseline = {
        "definition": {
            "nodes": [agent("keep"), agent("removed"), agent("forced"), agent("old_gap")],
        },
        "nodes": {key: {"inputs": {}} for key in ("keep", "forced")},
    }
    definition = Definition.model_validate(
        {
            "nodes": [
                agent("keep"),
                agent("added"),
                agent("forced"),
                agent("old_gap"),
                agent("descendant", ["old_gap"]),
            ],
        }
    )
    plan = impact.plan(
        baseline,
        definition,
        {key: {"inputs": {}} for key in ("keep", "forced", "old_gap")},
        ChangeReview(baseline_run_id=new_id(), force_rerun_node_keys=["forced"]),
        {},
        set(),
    )
    assert plan["removed_node_keys"] == ["removed"]
    rows = plans({"change_plan": plan})
    assert rows["keep"]["status"] == "unchanged"
    assert rows["added"]["reasons"][0]["code"] == "node_added"
    assert rows["forced"]["reasons"][0]["code"] == "node_forced"
    assert rows["old_gap"]["status"] == "needs_confirmation"
    assert any(reason["code"] == "upstream_uncertain" for reason in rows["descendant"]["reasons"])
