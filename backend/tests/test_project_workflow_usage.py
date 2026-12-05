from types import SimpleNamespace

from sqlalchemy import select

from tests.test_project_workflows import create_flow, find_node, post, preflight, wait_until
from workbench.conversations.models import ConversationExecution
from workbench.project_workflows.models import NodeBinding, NodeRun
from workbench.project_workflows.usage import _human_wait, _upstream_wait
from workbench.runtime.models import IssueRun, RunStep, StepAttempt


async def test_usage_counts_real_attempt_ids_and_only_exposes_handoff_metadata(
    client, database, settings
):
    flow, _ = create_flow(client)
    path, body = preflight(client, flow)
    run_id = post(client, path, body, "usage-run").json()["run_id"]
    endpoint = f"/api/project-workflow-runs/{run_id}/usage"
    initial = client.get(endpoint).json()
    assert initial["totals"]["attempts"] == 0
    assert initial["totals"]["tokens"]["input_tokens"]["status"] == "missing"
    assert initial["handoffs"]["edges"] == []
    detail = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    evidence = find_node(detail, "evidence")
    source = find_node(detail, "draft")["output"]
    with database.transaction() as db:
        execution = db.get(ConversationExecution, evidence["execution_id"])
        step = db.scalar(
            select(RunStep)
            .join(IssueRun, RunStep.issue_run_id == IssueRun.id)
            .where(IssueRun.workflow_run_id == execution.workflow_id)
        )
        attempt = db.scalar(select(StepAttempt).where(StepAttempt.step_id == step.id))
        attempt.request = {
            **attempt.request,
            "model_spec": {"provider": "channel"},
            "context_manifest": {"loaded": {"artifact_ids": [source["id"]]}},
        }
        attempt.usage = {
            "prompt_tokens": 50,
            "completion_tokens": 12,
            "prompt_tokens_details": {"cached_tokens": 25},
            "cached_tokens": 999,
        }
        attempt.tool_response = {"diagnostics": {"input_submitted": True}}
        db.add_all(
            [
                StepAttempt(
                    step_id=step.id,
                    number=2,
                    status="failed",
                    request={"raw_secret": "very-sensitive-data"},
                    usage={"input_tokens": 7},
                    finished_at=attempt.finished_at,
                ),
                StepAttempt(
                    step_id=step.id,
                    number=3,
                    status="not_sent",
                    request={},
                    usage={"input_tokens": 1000, "output_tokens": 1000},
                ),
            ]
        )
        target = db.scalar(select(NodeRun).filter_by(run_id=run_id, node_key="evidence"))
        bound = db.scalar(select(NodeBinding).filter_by(node_run_id=target.id))
        db.add(
            NodeBinding(
                node_run_id=target.id,
                input_key="proposal_repeat",
                upstream_node_id=bound.upstream_node_id,
                artifact_id=bound.artifact_id,
                source={**bound.source, "label": "very-sensitive-data"},
                content_hash=bound.content_hash,
            )
        )

    response = client.get(endpoint)
    assert response.status_code == 200, response.text
    usage = response.json()
    measured = next(row for row in usage["nodes"] if row["node_key"] == "evidence")
    assert measured["attempts"] == 2 and measured["failed_attempts"] == 1
    assert measured["not_sent_attempts"] == 1
    assert measured["tokens"]["input_tokens"]["value"] == 57
    assert measured["tokens"]["output_tokens"] == {
        "status": "partial",
        "value": None,
        "observed_sum": 12,
        "observed_attempts": 1,
        "missing_attempts": 1,
    }
    assert measured["tokens"]["cached_tokens"]["observed_sum"] == 25
    assert usage["totals"]["tokens"]["input_tokens"]["status"] == "partial"
    assert usage["totals"]["human_wait_seconds"]["status"] == "observed"
    assert usage["totals"]["upstream_wait_seconds"]["status"] == "observed"
    handoffs = usage["handoffs"]
    assert handoffs["repeated_bindings"] == 1
    assert handoffs["repeated_source_uses"] == 1
    assert handoffs["observed_edges"] == 1
    edge = next(edge for edge in handoffs["edges"] if edge["target_node_key"] == "evidence")
    assert edge["source_id"] == source["id"] and edge["version_number"] == source["version"]
    assert edge["input_keys"] == ["proposal", "proposal_repeat"]
    assert edge["status"] == "observed" and edge["observed_attempts"] == 1
    assert "very-sensitive-data" not in response.text
    assert "bytes" not in response.text
    assert client.get("/api/project-workflow-runs/not-found/usage").status_code == 404


def test_wait_breakdown_unions_parallel_intervals_and_handles_incomplete_history():
    def transition(key, status, at):
        return SimpleNamespace(node_key=key, data={"status": status}, created_at=at)

    run = SimpleNamespace(created_at=100)
    manual = {"first": "succeeded", "second": "awaiting_review", "legacy": "succeeded"}
    events = [
        transition("first", "awaiting_input", 101),
        transition("second", "awaiting_review", 105),
        transition("first", "succeeded", 109),
    ]
    wait = _human_wait(events, run, manual, 112)
    assert wait["observed_sum"] == 11 and wait["status"] == "partial"
    assert _human_wait(events, run, {"first": "succeeded"}, 112)["value"] == 8
    assert _human_wait(events[:1], run, {"first": "succeeded"}, 112)["status"] == "missing"

    definitions = {"first": {}, "second": {"depends_on": ["first"]}}
    nodes = [
        SimpleNamespace(node_key="first", status="succeeded"),
        SimpleNamespace(node_key="second", status="queued"),
    ]
    assert _upstream_wait(events, run, definitions, nodes, 112)["value"] == 9
    assert _upstream_wait(events[:1], run, definitions, nodes, 112)["status"] == "missing"
    assert _upstream_wait([], run, {"first": {}}, nodes[:1], 112)["value"] == 0
