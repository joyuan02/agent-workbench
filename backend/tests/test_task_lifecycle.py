import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.test_task_stages import detail, message, role, stage, task, tick_until
from workbench.runtime.providers import ModelResult
from workbench.worker import Worker


def delete_task(client, item, children=False, key="delete"):
    preview = client.get("/api/conversations/" + item["id"] + "/deletion-preview").json()
    return client.request(
        "DELETE",
        "/api/conversations/" + item["id"],
        json={
            "expected_revision": preview["revision"],
            "include_children": children,
            "scope_hash": preview["scope_hash"],
        },
        headers={"Idempotency-Key": key},
    )


def restore(client, item, key="restore"):
    current = detail(client, item)
    return client.post(
        "/api/conversations/" + item["id"] + "/restore",
        json={"expected_revision": current["revision"]},
        headers={"Idempotency-Key": key},
    )


def test_mac_identity_is_atomic_stable_and_not_recycled(client):
    owner = role(client, "编号主体")

    def create(index):
        response = client.post(
            "/api/conversations",
            json={"title": "并发编号" + str(index), "owner_agent_id": owner["id"]},
        )
        assert response.status_code == 201, response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(create, range(10)))
    codes = [r["task_code"] for r in rows]
    assert len(set(codes)) == 10 and all(code.startswith("MAC-") for code in codes)
    selected = rows[0]
    assert delete_task(client, selected).status_code == 200
    assert selected["id"] not in {r["id"] for r in client.get("/api/conversations").json()}
    assert selected["id"] in {r["id"] for r in client.get("/api/conversations?deleted=true").json()}
    assert message_response(client, selected).status_code == 409
    restored = restore(client, selected)
    assert restored.status_code == 200 and restored.json()["task_code"] == selected["task_code"]
    assert restored.json()["stage"] == "prepare"
    assert int(create(99)["task_code"][4:]) > max(int(c[4:]) for c in codes)
    private = client.post(
        "/api/conversations",
        json={
            "kind": "private",
            "title": "私聊",
            "members": [{"agent_version_id": owner["version_id"]}],
        },
    ).json()
    assert private["task_code"] is None


def message_response(client, item):
    return client.post(
        "/api/conversations/" + item["id"] + "/messages",
        json={"content": "不应执行"},
        headers={"Idempotency-Key": "deleted-message"},
    )


def test_delete_is_guarded_idempotent_and_retains_children_by_default(client):
    owner = role(client, "父子主体")
    parent = task(client, owner)
    child = task(client, owner, parent_issue_id=parent["issue_id"])
    preview = client.get("/api/conversations/" + parent["id"] + "/deletion-preview").json()
    another = task(client, owner, parent_issue_id=parent["issue_id"])
    url = "/api/conversations/" + parent["id"]
    stale = client.request(
        "DELETE",
        url,
        json={
            "expected_revision": preview["revision"],
            "include_children": True,
            "scope_hash": preview["scope_hash"],
        },
        headers={"Idempotency-Key": "stale"},
    )
    assert stale.status_code == 409
    preview = client.get(url + "/deletion-preview").json()
    payload = {
        "expected_revision": preview["revision"],
        "include_children": False,
        "scope_hash": preview["scope_hash"],
    }
    first = client.request("DELETE", url, json=payload, headers={"Idempotency-Key": "same"})
    second = client.request("DELETE", url, json=payload, headers={"Idempotency-Key": "same"})
    assert first.status_code == second.status_code == 200
    for item in [child, another]:
        current = detail(client, item)
        assert current["deleted_at"] is None and current["parent_issue_id"] is None
    assert restore(client, parent).status_code == 200
    # Replaying the old delete after restoration must not delete the task again.
    assert (
        client.request("DELETE", url, json=payload, headers={"Idempotency-Key": "same"}).status_code
        == 200
    )
    assert detail(client, parent)["deleted_at"] is None


def test_cascade_delete_and_individual_restore_leave_work_stopped(client):
    owner = role(client, "级联主体")
    parent = task(client, owner)
    child = task(client, owner, parent_issue_id=parent["issue_id"])
    grandchild = task(client, owner, parent_issue_id=child["issue_id"])
    message(client, grandchild, "准备中的要求")
    assert delete_task(client, parent, children=True).status_code == 200
    assert all(detail(client, item)["deleted_at"] for item in [parent, child, grandchild])
    assert detail(client, grandchild)["executions"][0]["status"] == "cancelled"
    restored = restore(client, grandchild)
    assert restored.status_code == 200
    assert restored.json()["parent_issue_id"] is None
    assert restored.json()["stage"] == "prepare"
    assert detail(client, child)["deleted_at"] is not None


@pytest.mark.asyncio
async def test_deleting_inflight_task_never_wakes_successor_after_late_reply(
    client, database, settings, monkeypatch
):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        entered.set()
        await release.wait()
        return ModelResult("迟到的成果", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "取消甲")
    role(client, "取消乙")
    item = task(client, owner, "先起草，完成后 @取消乙 审查")
    stage(client, item, "running")
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    assert delete_task(client, item).status_code == 200
    assert restore(client, item).json()["stage"] == "prepare"
    release.set()
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "cancelled")
    assert calls == [owner["name"]]
    assert detail(client, item)["stage"] == "prepare"
    record = client.get("/api/agents/" + owner["id"] + "/history").json()["items"][0]
    assert record["status"] == "cancelled"
    assert record["task_code"] == item["task_code"]


@pytest.mark.asyncio
async def test_deletion_invalidates_pending_approval_and_all_write_entrypoints(
    client, database, settings, monkeypatch
):
    from tests.test_permissions import change, policy, tool_model

    owner = role(client, "删除确认主体")
    policy(client, owner, mode="ask")
    tool_model(monkeypatch, change("删除后不应创建"))
    item = task(client, owner)
    stage(client, item, "running")
    worker = Worker(database, settings)
    await tick_until(
        worker,
        lambda: any(
            e["finish_reason"] == "approval_required" for e in detail(client, item)["executions"]
        ),
    )
    before = detail(client, item)
    execution = before["executions"][0]
    op = client.get("/api/permissions/operations?pending=true").json()[0]
    assert delete_task(client, item).status_code == 200
    current = detail(client, item)
    assert current["executions"][0]["status"] == "cancelled"
    assert not current["executions"][0]["can_retry"]
    decision = client.post(
        "/api/permissions/operations/" + op["id"] + "/decision",
        json={"decision": "approve", "expected_digest": op["digest"]},
    )
    assert decision.status_code == 409
    denied = client.get("/api/permissions/operations").json()[0]
    assert denied["status"] == "denied" and denied["result"]["code"] == "task_deleted"
    base = "/api/conversations/" + item["id"]
    assert (
        client.post(
            base + "/stage",
            json={"stage": "running", "expected_revision": current["revision"]},
            headers={"Idempotency-Key": "bad-stage"},
        ).status_code
        == 409
    )
    assert (
        client.post(base + "/members", json={"agent_version_id": owner["version_id"]}).status_code
        == 409
    )
    assert (
        client.post(base + "/materials", json={"name": "材料", "content": "不应写入"}).status_code
        == 409
    )
    assert (
        client.post(
            "/api/conversation-executions/" + execution["id"] + "/actions", json={"action": "retry"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/issue-runs/" + execution["run_id"] + "/actions", json={"action": "resume"}
        ).status_code
        == 409
    )
    await worker.tick()
    assert not any(a["name"] == "删除后不应创建" for a in client.get("/api/agents").json())


def test_cascade_cancels_legacy_child_without_conversation_wrapper(client, database):
    from sqlalchemy import select

    from tests.conftest import create_single
    from workbench.conversations.models import Conversation
    from workbench.issues.models import Issue
    from workbench.runtime.models import IssueRun

    parent = task(client, role(client, "旧任务父"))
    child = create_single(client)
    with database.transaction() as db:
        db.get(Issue, child["id"]).parent_id = parent["issue_id"]
        assert db.scalar(select(Conversation).where(Conversation.issue_id == child["id"])) is None
    workflow = client.post(
        "/api/workflow-runs",
        json={"issue_ids": [child["id"]]},
        headers={"Idempotency-Key": "legacy-child"},
    )
    assert workflow.status_code == 202, workflow.text
    run_id = workflow.json()["runs"][0]["id"]
    assert delete_task(client, parent, children=True).status_code == 200
    with database.transaction() as db:
        assert db.get(IssueRun, run_id).status == "cancelled"
        assert db.get(Issue, child["id"]).deleted_at
    from workbench.conversations.registry import import_existing_issues

    with database.transaction() as db:
        import_existing_issues(db)
        wrapper = db.scalar(select(Conversation).where(Conversation.issue_id == child["id"]))
        assert wrapper is not None and wrapper.stage == "prepare"


def test_deleting_upstream_does_not_delete_dependent_and_reports_missing_output(client, database):
    from tests.conftest import create_single
    from workbench.runtime.models import IssueRun
    from workbench.runtime.service import resolve_dependencies

    source = task(client, role(client, "被依赖的主体"))
    target = create_single(client)
    with database.transaction() as db:
        from workbench.runtime.models import WorkflowRun

        workflow = WorkflowRun(
            title="依赖测试",
            status="running",
            idempotency_key="missing-output",
            request_hash="x",
            snapshot={},
            max_calls=5,
        )
        db.add(workflow)
        db.flush()
        source_run = IssueRun(
            workflow_run_id=workflow.id,
            issue_id=source["issue_id"],
            status="queued",
            manifest={"title": source["title"], "config": {"max_calls": 5}},
        )
        db.add(source_run)
        db.flush()
        target_run = IssueRun(
            workflow_run_id=workflow.id,
            issue_id=target["id"],
            status="waiting_dependencies",
            manifest={
                "title": target["title"],
                "config": {"input_artifact_ids": [], "max_calls": 5},
            },
            dependencies=[{"run_id": source_run.id, "artifact_id": None}],
        )
        db.add(target_run)
        db.flush()
        target_run_id = target_run.id
    assert delete_task(client, source).status_code == 200
    with database.transaction() as db:
        resolve_dependencies(db)
        dependent = db.get(IssueRun, target_run_id)
        assert dependent.status == "failed" and dependent.finish_reason == "upstream_deleted"
        assert "已删除" in dependent.error
        assert db.get(IssueRun, source_run.id).status == "cancelled"
    assert any(item["id"] == target["id"] for item in client.get("/api/issues").json())


@pytest.mark.asyncio
async def test_worker_restart_finishes_deleted_cancellation_instead_of_pausing(
    client, database, settings, monkeypatch
):
    from sqlalchemy import select

    from workbench.runtime.models import IssueRun

    entered = asyncio.Event()

    async def complete(self, request):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, role(client, "中断取消主体"))
    stage(client, item, "running")
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    assert delete_task(client, item).status_code == 200
    for running in worker.tasks:
        running.cancel()
    await asyncio.gather(*worker.tasks, return_exceptions=True)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.issue_id == item["issue_id"]))
        assert run.status == "cancel_requested"
        run.lease_expires_at = 0
    replacement = Worker(database, settings)
    await tick_until(
        replacement, lambda: detail(client, item)["executions"][0]["status"] == "cancelled"
    )
    assert restore(client, item).json()["stage"] == "prepare"
    assert detail(client, item)["executions"][0]["status"] == "cancelled"
