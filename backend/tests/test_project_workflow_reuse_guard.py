from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from tests.test_project_workflow_comparison import ended_run
from tests.test_project_workflows import create_flow
from tests.test_task_stages import task
from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.errors import DomainError
from workbench.project_workflows.models import NodeRun, ProjectWorkflowRun
from workbench.project_workflows.reuse_guard import MARKER, guard_reused_nodes, guard_run
from workbench.resources.scopes import check_sources
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.models import Artifact, IssueRun


async def test_reuse_guard_checks_origin_scope_and_full_blob_hash(client, database, settings):
    flow, agents = create_flow(client)
    item = task(client, agents[-1], project_id=flow["project_id"])
    material = client.post(
        f"/api/conversations/{item['id']}/materials",
        json={"name": "留档材料", "content": "固定场地开放条件"},
    ).json()
    definition = deepcopy(flow["definition"])
    definition["sources"] = [{"key": "booking", "kind": "material"}]
    next(spec for spec in definition["nodes"] if spec["key"] == "draft")["inputs"]["conditions"] = {
        "source_key": "booking"
    }
    edit = client.put(
        f"/api/project-workflows/{flow['id']}",
        json={
            "expected_revision": flow["draft_revision"],
            "title": flow["title"],
            "definition": definition,
            "mapping": flow["mapping"],
            "role_bindings": flow["role_bindings"],
        },
    )
    assert edit.status_code == 200, edit.text
    baseline = await ended_run(
        client,
        database,
        settings,
        edit.json(),
        "source",
        static_bindings={"booking": {"kind": "material", "id": material["id"]}},
    )
    store = ArtifactStore(settings.artifact_dir)
    with database.transaction() as db:
        origin = db.scalar(select(NodeRun).filter_by(run_id=baseline["id"], node_key="draft"))
        artifact = db.get(Artifact, origin.output_artifact_id)
        planned = {
            "key": "draft",
            "reuse": {
                "origin_run_id": baseline["id"],
                "origin_node_run_id": origin.id,
                "artifact_id": artifact.id,
                "content_hash": artifact.content_hash,
            },
        }
        snapshot = {"change_plan": {"nodes": [planned]}}
        resumed = ProjectWorkflowRun(
            project_workflow_id=flow["id"],
            snapshot=snapshot,
            snapshot_hash=fingerprint(snapshot),
        )
        db.add(resumed)
        db.flush()
        candidate = NodeRun(
            run_id=resumed.id,
            node_key=origin.node_key,
            conversation_id=origin.conversation_id,
            output_artifact_id=origin.output_artifact_id,
            status="succeeded",
            reused_from_node_run_id=origin.id,
        )
        db.add(candidate)
        db.flush()
        origin_id, candidate_id, run_id, issue_run_id = (
            origin.id,
            candidate.id,
            resumed.id,
            artifact.issue_run_id,
        )
        output_path = store.root / artifact.storage_key
        guard_reused_nodes(db, flow["project_id"], [origin_id], store=store)
        guard_run(db, resumed, store=store)

    dispatch = SimpleNamespace(
        manifest={
            "inputs": {"project_workflow_project_id": flow["project_id"], MARKER: [candidate_id]}
        },
        bound_input_ids=[],
    )
    with database.transaction() as db:
        check_sources(db, dispatch)
        db.get(Conversation, item["id"]).project_id = None
    with database.transaction() as db:
        with pytest.raises(DomainError, match="固定版本已变化") as changed:
            check_sources(db, dispatch)
        assert changed.value.code == "reuse_source_changed"
        db.get(Conversation, item["id"]).project_id = flow["project_id"]

    output_path.write_text("存储内容被修改", encoding="utf-8")
    with database.transaction() as db:
        # In-call checks only use durable metadata. Admission/finalization inspect actual bytes.
        check_sources(db, dispatch)
        with pytest.raises(DomainError) as corrupt:
            guard_run(db, db.get(ProjectWorkflowRun, run_id), store=store)
        assert corrupt.value.code == "reuse_source_changed"
        assert corrupt.value.details["cause"] == "artifact_integrity"

    with database.transaction() as db:
        old_execution = db.get(IssueRun, issue_run_id)
        old_execution.manifest = {**old_execution.manifest, "steps": [{}]}
        db.flush()
        with pytest.raises(DomainError) as malformed:
            check_sources(db, dispatch)
        assert malformed.value.code == "reuse_source_changed"
        assert malformed.value.details["cause"] == "lineage_proof_invalid"
