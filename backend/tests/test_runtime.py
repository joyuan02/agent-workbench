import asyncio

import pytest
from sqlalchemy import select

from workbench.common import now
from workbench.errors import DomainError, LeaseLost
from workbench.runtime.artifacts import ArtifactStore, read_allowed_inputs
from workbench.runtime.context import build_request
from workbench.runtime.executor import IssueExecutor
from workbench.runtime.models import Artifact, IssueRun, RunStep, StepAttempt
from workbench.runtime.providers import DemoProvider
from workbench.runtime.store import RuntimeStore

from .conftest import create_single, drain, start_template


def test_four_issue_parallel_isolation_and_version_binding(client, database, settings):
    started = start_template(client)
    drain(database, settings, started["id"])
    detail = client.get(f"/api/workflow-runs/{started['id']}").json()
    assert detail["status"] == "succeeded"
    runs = detail["runs"]
    support, critic, synthesis = runs[1:]
    assert len(support["bound_input_ids"]) == 1
    assert support["bound_input_ids"] == critic["bound_input_ids"]
    assert len(synthesis["bound_input_ids"]) == 3
    support_context = client.get(f"/api/issue-runs/{support['id']}/context").json()
    critic_context = client.get(f"/api/issue-runs/{critic['id']}/context").json()
    assert support_context["attempts"][0]["request"]["input_ids"] == support["bound_input_ids"]
    assert critic_context["attempts"][0]["request"]["input_ids"] == critic["bound_input_ids"]
    support_artifact = next(a for a in detail["artifacts"] if a["issue_run_id"] == support["id"])
    assert support_artifact["id"] not in str(critic_context["attempts"])
    with database.transaction() as session:
        times = {}
        for run in (support, critic):
            step = session.scalar(select(RunStep).where(RunStep.issue_run_id == run["id"]))
            attempt = session.scalar(select(StepAttempt).where(StepAttempt.step_id == step.id))
            times[run["id"]] = (attempt.started_at, attempt.finished_at)
        assert max(value[0] for value in times.values()) < min(value[1] for value in times.values())
    artifact = client.get(f"/api/artifacts/{detail['artifacts'][-1]['id']}").json()
    assert artifact["validation"]["provider"] == "demo"
    assert "演示模式" in artifact["content"]
    assert client.get(f"/api/artifacts/{artifact['id']}/download").content


def test_background_and_roles_frozen_after_start(client, database, settings):
    started = start_template(client)
    parent = next(i for i in client.get("/api/issues").json() if not i["parent_id"])
    payload = {key: parent[key] for key in ("title", "parent_id", "dependency_ids", "config")}
    payload["config"] = {**payload["config"], "background": "NEW_BACKGROUND_SENTINEL"}
    payload["expected_revision"] = parent["revision"]
    assert client.patch(f"/api/issues/{parent['id']}", json=payload).status_code == 200
    agent = client.get("/api/agents").json()[0]
    payload = {key: agent[key] for key in ("name", "description", "config")}
    payload["config"] = {**payload["config"], "instructions": "NEW_ROLE_SENTINEL"}
    payload["expected_revision"] = agent["revision"]
    assert client.post(f"/api/agents/{agent['id']}/versions", json=payload).status_code == 201
    drain(database, settings, started["id"])
    for run in started["runs"]:
        context = client.get(f"/api/issue-runs/{run['id']}/context").text
        assert "NEW_BACKGROUND_SENTINEL" not in context
        assert "NEW_ROLE_SENTINEL" not in context


def test_pause_resume_and_cancel_queued(client, database, settings):
    issue = create_single(client)
    started = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "pause"},
    ).json()
    run_id = started["runs"][0]["id"]
    assert (
        client.post(f"/api/issue-runs/{run_id}/actions", json={"action": "pause"}).json()["status"]
        == "paused"
    )
    assert (
        client.post(f"/api/issue-runs/{run_id}/actions", json={"action": "resume"}).json()["status"]
        == "queued"
    )
    drain(database, settings, started["id"])
    assert client.get(f"/api/workflow-runs/{started['id']}").json()["used_calls"] == 1
    second = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "cancel"},
    ).json()
    run_id = second["runs"][0]["id"]
    assert (
        client.post(f"/api/issue-runs/{run_id}/actions", json={"action": "cancel"}).json()["status"]
        == "cancelled"
    )
    assert (
        client.post(f"/api/issue-runs/{run_id}/actions", json={"action": "resume"}).status_code
        == 409
    )


def test_review_budget_stops_with_partial_result(client, database, settings):
    issue = create_single(client, mode="review", participants=2)
    started = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]], "max_calls": 1},
        headers={"Idempotency-Key": "budget"},
    ).json()
    drain(database, settings, started["id"])
    result = client.get(f"/api/workflow-runs/{started['id']}").json()
    assert result["status"] == "partial" and result["used_calls"] == 1
    assert result["runs"][0]["finish_reason"] == "budget_exhausted"
    assert len(result["artifacts"]) == 1
    assert result["artifacts"][0]["output_slot"] != "result"


def test_concurrent_branches_share_atomic_budget(client, database, settings):
    started = start_template(client, max_calls=2)
    drain(database, settings, started["id"])
    result = client.get(f"/api/workflow-runs/{started['id']}").json()
    assert result["used_calls"] == 2
    assert result["status"] == "partial"
    assert result["runs"][-1]["status"] == "waiting_dependencies"


def test_independent_analysts_do_not_receive_peer_history(client, database, settings):
    issue = create_single(client, mode="independent", participants=3)
    started = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "independent"},
    ).json()
    drain(database, settings, started["id"])
    context = client.get(f"/api/issue-runs/{started['runs'][0]['id']}/context").json()
    independent = [
        a["request"] for a in context["attempts"] if a["request"]["phase"] == "independent"
    ]
    assert len(independent) == 2
    assert all(
        request["input_ids"] == [] and len(request["messages"]) == 2 for request in independent
    )
    synthesis = next(
        a["request"] for a in context["attempts"] if a["request"]["phase"] == "synthesis"
    )
    assert len(synthesis["input_ids"]) == 2


def test_branch_retry_does_not_rerun_successful_peer(client, database, settings, monkeypatch):
    gate = {"fail": True}

    class FailingCritic(DemoProvider):
        async def complete(self, request):
            if gate["fail"] and request["actor_name"] == "反驳专家":
                raise DomainError("test_failure", "controlled failure")
            return await super().complete(request)

    monkeypatch.setattr("workbench.runtime.executor.provider_for", lambda *_args: FailingCritic())
    started = start_template(client)
    drain(database, settings, started["id"])
    result = client.get(f"/api/workflow-runs/{started['id']}").json()
    assert result["status"] == "failed"
    support_calls = result["runs"][1]["used_calls"]
    critic = result["runs"][2]
    gate["fail"] = False
    assert (
        client.post(f"/api/issue-runs/{critic['id']}/actions", json={"action": "retry"}).status_code
        == 200
    )
    drain(database, settings, started["id"])
    result = client.get(f"/api/workflow-runs/{started['id']}").json()
    assert result["status"] == "succeeded"
    assert result["runs"][1]["used_calls"] == support_calls
    assert result["runs"][2]["used_calls"] == 2


def test_expired_lease_recovery_rejects_stale_worker(client, database, settings):
    issue = create_single(client)
    assert (
        client.post(
            "/api/workflow-runs",
            json={"issue_ids": [issue["id"]]},
            headers={"Idempotency-Key": "lease"},
        ).status_code
        == 202
    )
    store = RuntimeStore(database, settings.lease_seconds)
    first = store.claim("first")
    artifact_store = ArtifactStore(settings.resolved_artifact_dir())
    with database.transaction() as session:
        run = session.get(IssueRun, first.run_id)
        step = session.scalar(select(RunStep).where(RunStep.issue_run_id == run.id))
        request = build_request(session, artifact_store, run, step)
        step_id = step.id
    attempt_id = store.reserve_attempt(first, step_id, request)
    with database.transaction() as session:
        session.get(IssueRun, first.run_id).lease_expires_at = now() - 1
    assert store.claim("second") is None
    response = client.post(f"/api/issue-runs/{first.run_id}/actions", json={"action": "retry"})
    assert response.status_code == 200
    second = store.claim("manual-retry")
    assert second.token > first.token
    with pytest.raises(LeaseLost):
        store.finish(first, "succeeded", "stale")
    with database.transaction() as session:
        assert session.get(StepAttempt, attempt_id).status == "unknown"
    asyncio.run(IssueExecutor(store, artifact_store, settings).execute(second))
    with database.transaction() as session:
        run = session.get(IssueRun, second.run_id)
        assert run.status == "succeeded"
        assert run.used_calls == 2


def test_artifact_gateway_and_integrity(client, database, settings):
    started = start_template(client)
    drain(database, settings, started["id"])
    with database.transaction() as session:
        artifact = session.scalar(select(Artifact))
        store = ArtifactStore(settings.resolved_artifact_dir())
        with pytest.raises(DomainError) as forbidden:
            read_allowed_inputs(session, store, [artifact.id], set())
        assert forbidden.value.status == 403
        (store.root / artifact.storage_key).write_text("tampered", encoding="utf-8")
        with pytest.raises(DomainError) as corrupt:
            store.read(artifact)
        assert corrupt.value.code == "artifact_integrity"


def test_pause_during_call_preserves_completed_step(client, database, settings, monkeypatch):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        class WaitingProvider(DemoProvider):
            async def complete(self, request):
                entered.set()
                await release.wait()
                return await super().complete(request)

        monkeypatch.setattr(
            "workbench.runtime.executor.provider_for", lambda *_args: WaitingProvider()
        )
        issue = create_single(client)
        assert (
            client.post(
                "/api/workflow-runs",
                json={"issue_ids": [issue["id"]]},
                headers={"Idempotency-Key": "inflight-pause"},
            ).status_code
            == 202
        )
        store = RuntimeStore(database, settings.lease_seconds)
        lease = store.claim("worker")
        task = asyncio.create_task(
            IssueExecutor(store, ArtifactStore(settings.resolved_artifact_dir()), settings).execute(
                lease
            )
        )
        await entered.wait()
        response = client.post(f"/api/issue-runs/{lease.run_id}/actions", json={"action": "pause"})
        assert response.json()["status"] == "pause_requested"
        release.set()
        await task
        with database.transaction() as session:
            assert session.get(IssueRun, lease.run_id).status == "paused"
        client.post(f"/api/issue-runs/{lease.run_id}/actions", json={"action": "resume"})
        next_lease = store.claim("resumed")
        await IssueExecutor(
            store, ArtifactStore(settings.resolved_artifact_dir()), settings
        ).execute(next_lease)
        with database.transaction() as session:
            run = session.get(IssueRun, lease.run_id)
            assert run.status == "succeeded"
            assert run.used_calls == 1

    asyncio.run(scenario())


def test_control_action_cannot_overwrite_concurrent_completion(client, database):
    from workbench.errors import Conflict
    from workbench.runtime.service import apply_action

    issue = create_single(client)
    started = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "completion-race"},
    ).json()
    run_id = started["runs"][0]["id"]
    with database.transaction() as session:
        session.get(IssueRun, run_id).status = "running"
    with database.transaction() as stale:
        cached = stale.get(IssueRun, run_id)
        assert cached.status == "running"
        with database.transaction() as fresh:
            fresh.get(IssueRun, run_id).status = "succeeded"
        with pytest.raises(Conflict):
            apply_action(stale, run_id, "pause")
    with database.transaction() as session:
        assert session.get(IssueRun, run_id).status == "succeeded"


def test_artifacts_preserve_crlf_unicode_content(settings):
    from workbench.runtime.models import Artifact

    store = ArtifactStore(settings.resolved_artifact_dir())
    content = "# 中文\r\n\r\nContent\r\n"
    digest, key = store.write(content)
    artifact = Artifact(content_hash=digest, storage_key=key)
    assert store.read(artifact) == content


def test_context_limit_includes_own_history_and_keeps_partial_artifacts(
    client, database, settings, monkeypatch
):
    from workbench.runtime.providers import ModelResult

    monkeypatch.setattr("workbench.runtime.context.MAX_REQUEST_BYTES", 80000)

    class LargeDraft(DemoProvider):
        async def complete(self, request):
            if request["phase"] == "draft":
                return ModelResult("x" * 100000, {}, "demo")
            return await super().complete(request)

    monkeypatch.setattr("workbench.runtime.executor.provider_for", lambda *_args: LargeDraft())
    issue = create_single(client, mode="review", participants=2)
    started = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [issue["id"]]},
        headers={"Idempotency-Key": "oversized-history"},
    ).json()
    drain(database, settings, started["id"])
    result = client.get(f"/api/workflow-runs/{started['id']}").json()
    assert result["status"] == "failed"
    assert result["runs"][0]["finish_reason"] in ("context_limit", "context_budget")
    assert result["used_calls"] == 1
    assert len(result["artifacts"]) == 1
