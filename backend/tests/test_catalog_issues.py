from sqlalchemy import inspect, select

from workbench.catalog.models import AgentVersion
from workbench.runtime.models import WorkflowRun

from .conftest import create_single


def test_schema_migration_is_repeatable(client, database):
    database.migrate()
    tables = inspect(database.engine).get_table_names()
    assert {
        "agents",
        "issue_runs",
        "worker_heartbeats",
        "experiment_runs",
        "alembic_version",
    } <= set(tables)


def test_agent_publish_preserves_old_version(client, database):
    original = client.get("/api/agents").json()[0]
    payload = {key: original[key] for key in ("name", "description", "config")}
    payload["config"] = {**payload["config"], "instructions": "new instructions"}
    payload["expected_revision"] = original["revision"]
    updated = client.post(f"/api/agents/{original['id']}/versions", json=payload)
    assert updated.status_code == 201
    assert updated.json()["revision"] == 2
    with database.transaction() as session:
        assert (
            session.get(AgentVersion, original["version_id"]).config["instructions"]
            != "new instructions"
        )
    assert client.post(f"/api/agents/{original['id']}/versions", json=payload).status_code == 409


def test_dependencies_reject_cycles_and_parentage_is_separate(client):
    first = create_single(client)
    second = create_single(client)
    payload = {key: first[key] for key in ("title", "parent_id", "dependency_ids", "config")}
    payload.update(expected_revision=1, dependency_ids=[second["id"]])
    assert client.patch(f"/api/issues/{first['id']}", json=payload).status_code == 200
    payload = {key: second[key] for key in ("title", "parent_id", "dependency_ids", "config")}
    payload.update(expected_revision=1, dependency_ids=[first["id"]])
    response = client.patch(f"/api/issues/{second['id']}", json=payload)
    assert response.status_code == 422
    assert response.json()["code"] == "cycle"
    # A parent link is independently checked; it does not add an execution edge.
    payload["dependency_ids"] = []
    payload["parent_id"] = first["id"]
    assert client.patch(f"/api/issues/{second['id']}", json=payload).status_code == 200
    current = client.get(f"/api/issues/{first['id']}").json()
    payload = {key: current[key] for key in ("title", "parent_id", "dependency_ids", "config")}
    payload.update(expected_revision=current["revision"], parent_id=second["id"])
    assert client.patch(f"/api/issues/{first['id']}", json=payload).json()["code"] == "parent_cycle"


def test_issue_edit_conflict_and_missing_resources(client):
    issue = create_single(client)
    payload = {key: issue[key] for key in ("title", "parent_id", "dependency_ids", "config")}
    payload["expected_revision"] = 99
    assert client.patch(f"/api/issues/{issue['id']}", json=payload).status_code == 409
    assert client.get("/api/artifacts/not-real").status_code == 404
    assert (
        client.post(
            "/api/issues",
            json={
                "title": "invalid",
                "config": {
                    "goal": "x",
                    "participants": [{"slot": "a", "agent_version_id": "missing"}],
                },
            },
        ).status_code
        == 404
    )


def test_idempotent_start_and_active_run_constraint(client, database):
    issue = create_single(client)
    body = {"issue_ids": [issue["id"]], "max_calls": 5}
    first = client.post("/api/workflow-runs", json=body, headers={"Idempotency-Key": "same"})
    repeated = client.post("/api/workflow-runs", json=body, headers={"Idempotency-Key": "same"})
    assert first.status_code == repeated.status_code == 202
    assert first.json()["id"] == repeated.json()["id"]
    assert (
        client.post(
            "/api/workflow-runs", json={**body, "max_calls": 6}, headers={"Idempotency-Key": "same"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/workflow-runs", json=body, headers={"Idempotency-Key": "different"}
        ).status_code
        == 409
    )
    with database.transaction() as session:
        assert len(list(session.scalars(select(WorkflowRun)))) == 1


def test_preview_change_is_rejected(client):
    issue = create_single(client)
    body = {"issue_ids": [issue["id"]], "max_calls": 5}
    preview = client.post("/api/run-previews", json=body).json()
    payload = {key: issue[key] for key in ("title", "parent_id", "dependency_ids", "config")}
    payload.update(expected_revision=1, title="changed")
    assert client.patch(f"/api/issues/{issue['id']}", json=payload).status_code == 200
    response = client.post(
        "/api/workflow-runs",
        json={
            **body,
            "preview_hash": preview["plan_hash"],
        },
        headers={"Idempotency-Key": "preview"},
    )
    assert response.status_code == 409


def test_live_role_cannot_start_without_configuration(client):
    agent = client.post(
        "/api/agents",
        json={
            "name": "Live",
            "config": {"instructions": "x", "model": {"provider": "configured"}},
        },
    ).json()
    issue = client.post(
        "/api/issues",
        json={
            "title": "Live issue",
            "config": {
                "goal": "x",
                "participants": [{"slot": "live", "agent_version_id": agent["version_id"]}],
            },
        },
    ).json()
    response = client.post("/api/run-previews", json={"issue_ids": [issue["id"]]})
    assert response.status_code == 422
    assert response.json()["code"] == "model_not_configured"


def test_api_auth_and_cross_origin(tmp_path):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from workbench.config import Settings
    from workbench.main import create_app

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'secure.db'}",
        artifact_dir=tmp_path / "blobs",
        api_token=SecretStr("test-secret"),
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").status_code == 401
        headers = {"Authorization": "Bearer test-secret"}
        assert client.get("/api/health", headers=headers).status_code == 200
        assert (
            client.post(
                "/api/skills",
                json={"name": "x", "content": "x"},
                headers={**headers, "Origin": "https://untrusted.example"},
            ).status_code
            == 403
        )
        assert "test-secret" not in client.get("/api/health", headers=headers).text
