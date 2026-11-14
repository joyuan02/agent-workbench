import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from sqlalchemy import select

from workbench.catalog.models import AgentVersion
from workbench.conversations.models import ConversationExecution
from workbench.project_workflows.models import NodeRun
from workbench.runtime.models import Artifact
from workbench.runtime.providers import DemoProvider
from workbench.worker import Worker


def post(client, path, body, key):
    return client.post("/api" + path, json=body, headers={"Idempotency-Key": key})


def create_flow(client):
    project = post(
        client,
        "/projects",
        {"title": "社区二手书交换日", "background": "场地120分钟，签到后留30分钟交流。"},
        "project",
    ).json()
    template = client.get("/api/workflow-templates").json()[0]["versions"][0]
    agents = client.get("/api/agents").json()
    bindings = {
        key: agent["version_id"]
        for key, agent in zip(("author", "evidence", "reviewer"), agents, strict=False)
    }
    body = {
        "title": "交付评审",
        "mode": "template",
        "template_version_id": template["id"],
        "role_bindings": bindings,
    }
    project_path = f"/projects/{project['id']}"
    preview = post(client, project_path + "/workflow-setup-preview", body, "setup").json()
    response = post(
        client,
        project_path + "/workflows",
        {**body, "preview_hash": preview["preview_hash"]},
        "create",
    )
    assert response.status_code == 201, response.text
    return response.json(), agents


def preflight(client, flow, **extra):
    body = {"expected_revision": flow["draft_revision"], **extra}
    root = f"/project-workflows/{flow['id']}"
    result = post(client, root + "/run-preview", body, "check")
    assert result.status_code == 200 and result.json()["valid"], result.text
    return root + "/runs", {**body, "preview_hash": result.json()["preview_hash"]}


async def wait_until(client, database, settings, run_id, predicate):
    worker = Worker(database, settings)
    try:
        for _ in range(150):
            await worker.tick()
            result = client.get(f"/api/project-workflow-runs/{run_id}")
            assert result.status_code == 200, result.text
            if predicate(result.json()):
                return result.json()
            await asyncio.sleep(0.025)
        raise AssertionError(result.text)
    finally:
        if worker.tasks:
            await asyncio.gather(*worker.tasks, return_exceptions=True)
        await worker.clients.close()
        await worker.attachments.close()


def find_node(run, key):
    return next(node for node in run["nodes"] if node["key"] == key)


async def test_project_workflow_preserves_pinned_versions_and_bindings(client, database, settings):
    flow, agents = create_flow(client)
    path, body = preflight(client, flow)
    created = post(client, path, body, "start")
    assert created.status_code == 202, created.text
    run_id = created.json()["run_id"]
    assert post(client, path, body, "start").json()["run_id"] == run_id
    assert post(client, path, body, "start-again").status_code == 409
    edit = client.get(f"/api/conversations/{flow['mapping']['evidence']}").json()
    blocked = post(
        client,
        f"/conversations/{edit['id']}/stage",
        {"expected_revision": edit["revision"], "stage": "running"},
        "manual",
    )
    assert blocked.status_code == 409 and blocked.json()["code"] == "task_busy"
    agent = next(
        agent for agent in agents if agent["version_id"] == flow["role_bindings"]["evidence"]
    )
    changed = client.post(
        f"/api/agents/{agent['id']}/versions",
        json={
            "name": agent["name"],
            "description": agent["description"],
            "expected_revision": agent["revision"],
            "config": {**agent["config"], "instructions": "新版指令"},
        },
    )
    assert changed.status_code == 201, changed.text
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    assert find_node(run, "evidence")["agent_version_id"] == agent["version_id"]
    evidence, review, revision = (find_node(run, key) for key in ("evidence", "review", "revision"))
    assert {entry["artifact_id"] for entry in revision["inputs"]} == {
        evidence["output"]["id"],
        review["output"]["id"],
    }
    with database.transaction() as db:
        stored = db.get(ConversationExecution, evidence["execution_id"])
        assert stored.plan["participants"][0]["agent_version_id"] == agent["version_id"]
        assert (
            stored.plan["participants"][0]["agent_config"]["instructions"]
            == db.get(AgentVersion, agent["version_id"]).config["instructions"]
        )
        assert set(db.get(Artifact, revision["output"]["id"]).input_refs) == {
            evidence["output"]["id"],
            review["output"]["id"],
        }
        assert not stored.inputs["history"] and stored.inputs["memory"] is None
    gate = find_node(run, "accept")
    endpoint = f"/project-workflow-runs/{run_id}/nodes/accept/decision"
    decision = {
        "expected_revision": gate["revision"],
        "artifact_id": revision["output"]["id"],
        "expected_hash": revision["output"]["content_hash"],
        "action": "approve",
    }
    assert (
        post(client, endpoint, {**decision, "expected_hash": "0" * 64}, "wrong").status_code == 409
    )
    # A fresh Worker recovers the same waiting node from the database.
    waiting = await wait_until(
        client, database, settings, run_id, lambda value: value["status"] == "needs_attention"
    )
    assert find_node(waiting, "accept")["revision"] == gate["revision"]
    confirmed = post(client, endpoint, decision, "approve")
    assert confirmed.status_code == 200 and confirmed.json()["run_status"] == "completed", (
        confirmed.text
    )
    assert post(client, endpoint, decision, "approve").json() == confirmed.json()


def test_concurrent_start_and_cancel_release_reservations(client, database):
    flow, _ = create_flow(client)
    path, body = preflight(client, flow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda key: post(client, path, body, key), ["a", "b"]))
    assert sorted(response.status_code for response in replies) == [202, 409]
    run_id = next(response.json()["run_id"] for response in replies if response.status_code == 202)
    response = post(
        client,
        f"/project-workflow-runs/{run_id}/commands",
        {"action": "cancel", "expected_revision": 1},
        "cancel",
    )
    assert response.status_code == 200 and response.json()["status"] == "cancelled", response.text
    with database.transaction() as db:
        assert not db.scalar(select(NodeRun).where(NodeRun.reservation_released_at.is_(None)))


async def test_human_input_hard_limit_and_revision_run(client, database, settings):
    flow, _ = create_flow(client)
    definition = deepcopy(flow["definition"])
    definition["nodes"].insert(
        0,
        {
            "key": "conditions",
            "kind": "human_input",
            "title": "填写变化条件",
            "output_key": "setup",
            "fields": [
                {"key": "volunteers", "label": "志愿者人数", "type": "number", "min": 1, "max": 3}
            ],
        },
    )
    draft = next(node for node in definition["nodes"] if node["key"] == "draft")
    draft["depends_on"] = ["conditions"]
    draft["inputs"] = {"conditions": {"node_key": "conditions", "output_key": "setup"}}
    edited = client.put(
        f"/api/project-workflows/{flow['id']}",
        json={
            "expected_revision": flow["draft_revision"],
            "title": flow["title"],
            "definition": definition,
            "mapping": flow["mapping"],
            "role_bindings": flow["role_bindings"],
        },
    )
    assert edited.status_code == 200, edited.text
    flow = edited.json()
    from workbench.assurance.schemas import Notebook, NotebookUpdate, NumericCheck, Parameter
    from workbench.assurance.service import save_notebook
    from workbench.conversations.models import Conversation

    with database.transaction() as db:
        report = db.get(Conversation, flow["mapping"]["revision"])
        save_notebook(
            db,
            report,
            NotebookUpdate(
                expected_revision=0,
                data=Notebook(
                    parameters=[
                        Parameter(key="duration", label="所需时间", unit="分钟", value="138"),
                        Parameter(key="window", label="开放时间", unit="分钟", value="120"),
                    ],
                    checks=[
                        NumericCheck(
                            key="fits",
                            title="必须在开放时间内完成",
                            left="duration",
                            right="window",
                            unit="分钟",
                            hard=True,
                        )
                    ],
                ),
            ),
        )
    path, body = preflight(client, flow)
    response = post(client, path, body, "start")
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "conditions")["status"] == "awaiting_input",
    )
    human = find_node(run, "conditions")
    endpoint = f"/project-workflow-runs/{run_id}/nodes/conditions/submit"
    values = {"expected_revision": human["revision"], "values": {"volunteers": 2}}
    assert post(client, endpoint, {**values, "values": {"volunteers": 4}}, "bad").status_code == 422
    assert post(client, endpoint, values, "supply").status_code == 200
    assert post(client, endpoint, values, "supply").status_code == 200
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    assert find_node(run, "draft")["inputs"][0]["kind"] == "human_input"
    with database.transaction() as db:
        stored = db.get(ConversationExecution, find_node(run, "draft")["execution_id"])
        assert '"volunteers": 2' in stored.inputs["references"][0]["content"]
    gate = find_node(run, "accept")
    report = find_node(run, "revision")["output"]
    endpoint = f"/project-workflow-runs/{run_id}/nodes/accept/decision"
    decision = {
        "expected_revision": gate["revision"],
        "artifact_id": report["id"],
        "expected_hash": report["content_hash"],
        "action": "approve",
    }
    rejected = post(client, endpoint, decision, "cannot-adopt")
    assert rejected.status_code == 409 and rejected.json()["code"] == "acceptance_blocked", (
        rejected.text
    )
    requested = post(
        client,
        endpoint,
        {
            **decision,
            "action": "request_changes",
            "note": "请把签到时间改到场地约束内。",
            "target_node_key": "draft",
        },
        "revise",
    )
    assert requested.status_code == 200 and requested.json()["run_status"] == "changes_requested", (
        requested.text
    )
    new_path, new_body = preflight(client, flow, predecessor_run_id=run_id)
    new_run = post(client, new_path, new_body, "next-round")
    assert new_run.status_code == 202, new_run.text
    from workbench.project_workflows.models import ProjectWorkflowRun

    with database.transaction() as db:
        row = db.get(ProjectWorkflowRun, new_run.json()["run_id"])
        assert row.predecessor_run_id == run_id
        assert "请把签到时间改到场地约束内" in row.snapshot["nodes"]["draft"]["instruction"]


async def test_failed_parallel_node_retries_without_reexecuting_other_branch(
    client, database, settings, monkeypatch
):
    from workbench.errors import DomainError

    complete = DemoProvider.complete
    attempts = []

    async def transient(self, request):
        attempts.append(request["goal"])
        if (
            "检验方案主张" in request["goal"]
            and sum("检验方案主张" in goal for goal in attempts) == 1
        ):
            raise DomainError("workflow_test_failure", "测试中的首次失败")
        return await complete(self, request)

    monkeypatch.setattr(DemoProvider, "complete", transient)
    flow, _ = create_flow(client)
    path, body = preflight(client, flow)
    created = post(client, path, body, "start")
    assert created.status_code == 202, created.text
    run_id = created.json()["run_id"]
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: (
            find_node(value, "evidence")["status"] == "failed"
            and find_node(value, "review")["status"] == "succeeded"
        ),
    )
    failed = find_node(run, "evidence")
    prior = find_node(run, "review")["output"]["id"]
    retry = post(
        client,
        f"/project-workflow-runs/{run_id}/commands",
        {
            "action": "retry_failed_node",
            "node_key": "evidence",
            "expected_revision": failed["revision"],
        },
        "retry",
    )
    assert retry.status_code == 200, retry.text
    run = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda value: find_node(value, "accept")["status"] == "awaiting_review",
    )
    assert find_node(run, "evidence")["execution_id"] == failed["execution_id"]
    assert find_node(run, "review")["output"]["id"] == prior
    assert sum("独立检查约束" in goal for goal in attempts) == 1


def test_import_preserves_existing_tasks_and_only_waits_for_recorded_dependencies(client):
    project = post(client, "/projects", {"title": "原项目"}, "project").json()
    parent = post(
        client, "/conversations", {"title": "父任务", "project_id": project["id"]}, "parent"
    ).json()
    children = [
        post(
            client,
            "/conversations",
            {"title": title, "parent_issue_id": parent["issue_id"]},
            f"child-{index}",
        ).json()
        for index, title in enumerate(("第一步", "第二步"))
    ]
    body = {"title": "从原任务创建", "mode": "import", "parent_conversation_id": parent["id"]}
    path = f"/projects/{project['id']}"
    preview = post(client, path + "/workflow-setup-preview", body, "preview").json()
    assert {item["conversation_id"] for item in preview["tasks"]} == {
        child["id"] for child in children
    }
    assert all(not item["depends_on"] for item in preview["definition"]["nodes"])
    response = post(
        client, path + "/workflows", {**body, "preview_hash": preview["preview_hash"]}, "import"
    )
    assert response.status_code == 201, response.text
    assert set(response.json()["mapping"].values()) == {child["id"] for child in children}
