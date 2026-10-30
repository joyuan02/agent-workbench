import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from workbench.config import Settings
from workbench.db import Database
from workbench.main import create_app
from workbench.runtime.models import WorkflowRun
from workbench.worker import Worker


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        artifact_dir=tmp_path / "artifacts",
        model_api_key=SecretStr(""),
        model_name="",
        worker_concurrency=4,
        lease_seconds=10,
        credential_key_file=tmp_path / "secrets" / "channel.key",
        credential_key=SecretStr(""),
    )


@pytest.fixture
def database(settings: Settings):
    database = Database(settings.resolved_database_url())
    yield database
    database.close()


@pytest.fixture
def client(settings: Settings, database: Database):
    with TestClient(create_app(settings, database, seed=True)) as value:
        yield value


def start_template(client: TestClient, max_calls: int = 30, key: str = "start") -> dict:
    target = next(
        issue for issue in client.get("/api/issues").json() if issue["title"].startswith("综合评议")
    )
    response = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [target["id"]], "max_calls": max_calls},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    return response.json()


async def pump(database: Database, settings: Settings, workflow_id: str | None = None) -> None:
    worker = Worker(database, settings)
    try:
        for _ in range(200):
            await worker.tick()
            if workflow_id:
                with database.transaction() as session:
                    done = session.get(WorkflowRun, workflow_id).status != "running"
                if done and all(task.done() for task in worker.tasks):
                    await worker.tick()
                    return
            elif not worker.tasks:
                return
            await asyncio.sleep(0.025)
        raise AssertionError("Worker did not reach an observable terminal state")
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)
        await worker.clients.close()


def drain(database: Database, settings: Settings, workflow_id: str) -> None:
    asyncio.run(pump(database, settings, workflow_id))


def create_single(client: TestClient, mode: str = "single", participants: int = 1) -> dict:
    agents = client.get("/api/agents").json()
    response = client.post(
        "/api/issues",
        json={
            "title": f"Test {mode}",
            "config": {
                "goal": "检查执行结果",
                "mode": mode,
                "participants": [
                    {
                        "slot": f"member-{i}",
                        "agent_version_id": agents[i]["version_id"],
                        "responsibility": f"独立职责 {i}",
                    }
                    for i in range(participants)
                ],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()
