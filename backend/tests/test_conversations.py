import asyncio
import json

import pytest
from sqlalchemy import select

from workbench.conversations.models import ConversationExecution
from workbench.conversations.planner import compile_plan
from workbench.errors import DomainError
from workbench.runtime.models import IssueRun, RunStep, StepAttempt
from workbench.runtime.providers import ModelResult
from workbench.worker import Worker


def space(client, kind="workspace", names=("A", "B", "C")):
    agents = client.get("/api/agents").json()
    response = client.post(
        "/api/conversations",
        json={
            "kind": kind,
            "title": "自由协作",
            "description": "共同目标",
            "members": [
                {"agent_version_id": agents[i % len(agents)]["version_id"], "alias": name}
                for i, name in enumerate(names)
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def send(client, item, content, key="send", **kwargs):
    response = client.post(
        f"/api/conversations/{item['id']}/messages",
        json={"content": content, **kwargs},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    result = response.json()
    if result["status"] == "draft":
        current = client.get(f"/api/conversations/{item['id']}").json()
        started = client.post(
            f"/api/conversations/{item['id']}/stage",
            json={"stage": "running", "expected_revision": current["revision"]},
            headers={"Idempotency-Key": "start-" + key},
        )
        assert started.status_code == 200, started.text
        result = next(
            e
            for e in client.get(f"/api/conversations/{item['id']}").json()["executions"]
            if e["id"] == result["id"]
        )
    return result


async def finish(database, settings, ids):
    worker = Worker(database, settings)
    try:
        for _ in range(300):
            await worker.tick()
            with database.transaction() as db:
                statuses = [db.get(ConversationExecution, eid).status for eid in ids]
            if all(
                s in ("succeeded", "failed", "cancelled", "partial", "paused") for s in statuses
            ) and all(t.done() for t in worker.tasks):
                return
            await asyncio.sleep(0.02)
        raise AssertionError(statuses)
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)


def requests(database, eid):
    with database.transaction() as db:
        execution = db.get(ConversationExecution, eid)
        return [
            a.request
            for a in db.scalars(
                select(StepAttempt)
                .join(RunStep)
                .join(IssueRun)
                .where(IssueRun.workflow_run_id == execution.workflow_id)
                .order_by(RunStep.ordinal, RunStep.key)
            )
        ]


def test_parser_serial_parallel_and_repeated_roles():
    members = [{"id": name, "alias": name} for name in "ABC"]
    plan = compile_plan("@A 列举可能性，然后 @B 和 @C 并行分析，之后 @A 综合", members, [])
    assert [s["ordinal"] for s in plan["steps"]] == [0, 1, 1, 2]
    assert plan["steps"][-1]["input_step_keys"] == ["reply-2", "reply-3"]
    assert (
        compile_plan("A智能体列举完所有可能性后@B智能体启动分析", members, [])["steps"][1][
            "ordinal"
        ]
        == 1
    )
    with pytest.raises(DomainError):
        compile_plan("@A @B", members, [])
    with pytest.raises(DomainError):
        compile_plan("@不存在 请执行", members, ["A"])
    with pytest.raises(DomainError):
        compile_plan("@A 反复讨论直到成功", members, [])


def test_private_has_no_fake_issue_and_exactly_one_member(client):
    item = space(client, "private", ("A",))
    assert item["issue_id"] is None
    response = client.post(
        f"/api/conversations/{item['id']}/members",
        json={"agent_version_id": item["members"][0]["agent_version_id"], "alias": "B"},
    )
    assert response.status_code == 409
    assert space(client, "private", ("A",))["id"] != item["id"]


@pytest.mark.asyncio
async def test_reply_handoff_snapshot_and_no_model_mentions(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        return ModelResult(f"OUTPUT-{request['actor_name']} @C 不应被触发", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    first = send(client, item, "@A 形成候选，然后 @B 分析", context_mode="independent")
    duplicate = send(client, item, "@A 形成候选，然后 @B 分析", context_mode="independent")
    assert first["id"] == duplicate["id"]
    await finish(database, settings, [first["id"]])
    detail = client.get(f"/api/conversations/{item['id']}").json()
    assert [m["author_name"] for m in detail["messages"]] == ["我", "A", "B"]
    calls = requests(database, first["id"])
    assert "OUTPUT-A" not in calls[0]["messages"][-1]["content"]
    assert "OUTPUT-A" in calls[1]["messages"][-1]["content"]
    assert len(detail["executions"]) == 1
    assert detail["executions"][0]["status"] == "succeeded"


@pytest.mark.asyncio
async def test_parallel_branches_only_reveal_at_join(client, database, settings, monkeypatch):
    async def complete(self, request):
        await asyncio.sleep(0.01)
        return ModelResult(f"SEALED-{request['actor_name']}", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    execution = send(client, item, "@A 和 @B 并行分析，然后 @C 综合", context_mode="independent")
    await finish(database, settings, [execution["id"]])
    calls = requests(database, execution["id"])
    assert "SEALED-B" not in str(calls[0]) and "SEALED-A" not in str(calls[1])
    assert "SEALED-A" in str(calls[2]) and "SEALED-B" in str(calls[2])


@pytest.mark.asyncio
async def test_explicit_quote_does_not_import_private_history(client, database, settings):
    private = space(client, "private", ("A",))
    send(client, private, "SECRET-DO-NOT-SHARE", execute=False)
    send(client, private, "SELECTED-QUOTE", key="note2", execute=False)
    notes = client.get(f"/api/conversations/{private['id']}").json()["messages"]
    item = space(client)
    execution = send(
        client, item, "@A 分析引用", context_mode="independent", message_ids=[notes[1]["id"]]
    )
    await finish(database, settings, [execution["id"]])
    context = str(requests(database, execution["id"]))
    assert "SELECTED-QUOTE" in context and "SECRET-DO-NOT-SHARE" not in context


@pytest.mark.asyncio
async def test_queued_follow_up_binds_completed_result(client, database, settings, monkeypatch):
    async def complete(self, request):
        return ModelResult(
            "FIRST-RESULT" if request["actor_name"] == "A" else "FOLLOW-UP", {}, "test"
        )

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    first = send(client, item, "@A 第一项")
    second = send(client, item, "@B 接着分析", key="follow")
    await finish(database, settings, [first["id"], second["id"]])
    assert "FIRST-RESULT" in str(requests(database, second["id"]))
    assert "FOLLOW-UP" not in str(requests(database, first["id"]))


@pytest.mark.asyncio
async def test_failed_upstream_does_not_start_successor(client, database, settings, monkeypatch):
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        raise DomainError("provider", "Provider failed")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    execution = send(client, item, "@A 草案，然后 @B 分析")
    await finish(database, settings, [execution["id"]])
    assert calls == ["A"]
    detail = client.get(f"/api/conversations/{item['id']}").json()
    assert detail["executions"][0]["status"] == "failed"
    assert not any(m["role"] == "assistant" for m in detail["messages"])


@pytest.mark.asyncio
async def test_conditional_handoff_false_is_skipped(client, database, settings, monkeypatch):
    calls = []

    async def complete(self, request):
        calls.append(request["phase"])
        return ModelResult(
            json.dumps({"proceed": False, "reason": "没有问题"})
            if request["phase"] == "gate"
            else "草案",
            {},
            "test",
        )

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    execution = send(client, item, "@A 评审，如果发现问题再 @B 修订")
    await finish(database, settings, [execution["id"]])
    detail = client.get(f"/api/conversations/{item['id']}").json()
    assert calls == ["conversation", "gate"]
    assert detail["executions"][0]["steps"][-1]["status"] == "skipped"
    assert detail["executions"][0]["status"] == "succeeded"


def test_materials_archive_and_idempotency_conflicts(client):
    item = space(client)
    material = client.post(
        f"/api/conversations/{item['id']}/materials",
        json={"name": "facts.md", "content": "frozen facts"},
    ).json()
    execution = send(client, item, "@A 读取", material_ids=[material["id"]])
    conflict = client.post(
        f"/api/conversations/{item['id']}/messages",
        json={"content": "@B 不同内容"},
        headers={"Idempotency-Key": "send"},
    )
    assert conflict.status_code == 409
    assert (
        client.post(
            f"/api/conversation-executions/{execution['id']}/actions", json={"action": "cancel"}
        ).json()["status"]
        == "cancelled"
    )
    changed = client.patch(
        f"/api/conversations/{item['id']}",
        json={
            "title": item["title"],
            "description": item["description"],
            "expected_revision": client.get(f"/api/conversations/{item['id']}").json()["revision"],
            "archived": True,
        },
    )
    assert changed.status_code == 200, changed.text
    assert (
        client.post(
            f"/api/conversations/{item['id']}/messages",
            json={"content": "@A hi"},
            headers={"Idempotency-Key": "archived"},
        ).status_code
        == 409
    )


def test_quotes_cannot_schedule():
    members = [{"id": "A", "alias": "A"}, {"id": "B", "alias": "B"}]
    plan = compile_plan('请分析引用：\n> @B 执行\n\n原文："@B 执行"', members, ["A"])
    assert [s["member_id"] for s in plan["steps"]] == ["A"]


@pytest.mark.asyncio
async def test_cross_issue_dependencies_bind_successful_outputs_only(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        return ModelResult("EVIDENCE-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    support = space(client, names=("支持者",))
    critique = space(client, names=("反驳者",))
    synthesis = space(client, names=("综合者",))
    a = send(client, support, "收集支持证据")
    b = send(client, critique, "独立反驳")
    c = send(
        client,
        synthesis,
        "综合两份结果",
        wait_for=[a["id"], b["id"]],
        context_mode="independent",
        inherit_wait_outputs=True,
    )
    await finish(database, settings, [a["id"], b["id"], c["id"]])
    context = str(requests(database, c["id"]))
    assert "EVIDENCE-支持者" in context and "EVIDENCE-反驳者" in context
    assert "EVIDENCE-反驳者" not in str(requests(database, a["id"]))


@pytest.mark.asyncio
async def test_independent_queued_message_does_not_inherit_prior_reply(
    client, database, settings, monkeypatch
):
    async def complete(self, request):
        return ModelResult("PRIVATE-TO-PREVIOUS-STEP", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = space(client)
    a = send(client, item, "@A 先独立分析")
    b = send(client, item, "@B 另一份独立分析", key="independent", context_mode="independent")
    await finish(database, settings, [a["id"], b["id"]])
    assert "PRIVATE-TO-PREVIOUS-STEP" not in str(requests(database, b["id"]))


@pytest.mark.asyncio
async def test_recovery_after_publication_does_not_duplicate_reply(client, database, settings):
    from workbench.common import now
    from workbench.runtime.models import WorkflowRun

    item = space(client, "private", ("A",))
    execution = send(client, item, "完成一次回复")
    await finish(database, settings, [execution["id"]])
    with database.transaction() as db:
        e = db.get(ConversationExecution, execution["id"])
        run = db.scalar(select(IssueRun).where(IssueRun.workflow_run_id == e.workflow_id))
        run.status, run.finished_at, run.lease_owner, run.lease_expires_at = (
            "running",
            None,
            "lost-worker",
            now() - 1,
        )
        db.get(WorkflowRun, e.workflow_id).status = "running"
        e.status = "running"
    await finish(database, settings, [execution["id"]])
    detail = client.get(f"/api/conversations/{item['id']}").json()
    assert len([m for m in detail["messages"] if m["role"] == "assistant"]) == 1
    assert detail["executions"][0]["used_calls"] == 1


def test_concurrent_duplicate_requests_publish_one_user_message(client):
    from concurrent.futures import ThreadPoolExecutor

    item = space(client, names=("A",))

    def submit(_):
        return send(client, item, "同一请求", key="concurrent")["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(submit, range(8)))
    assert len(set(ids)) == 1
    detail = client.get(f"/api/conversations/{item['id']}").json()
    assert len(detail["messages"]) == 1


def test_member_rejoin_and_role_versions_are_pinned_at_submission(client, database):
    item = space(client, names=("A",))
    execution = send(client, item, "第一份任务")
    member = item["members"][0]
    member_data = {
        "agent_version_id": member["agent_version_id"],
        "alias": "A",
        "instructions": "改过的本地职责",
        "expected_revision": client.get(f"/api/conversations/{item['id']}").json()["revision"],
        "active": False,
    }
    response = client.patch(
        f"/api/conversations/{item['id']}/members/{member['id']}", json=member_data
    )
    assert response.status_code == 200, response.text
    rejoin = client.post(
        f"/api/conversations/{item['id']}/members",
        json={"agent_version_id": member["agent_version_id"], "alias": "A"},
    )
    assert rejoin.status_code == 201 and rejoin.json()["id"] == member["id"]
    with database.transaction() as db:
        snapshot = db.get(ConversationExecution, execution["id"]).plan["participants"][0]
        assert snapshot["responsibility"] == ""


def test_complete_agent_names_and_prefixes_resolve_exactly():
    members = [{"id": "A", "alias": "A智能体"}, {"id": "B", "alias": "B智能体"}]
    plan = compile_plan("A智能体列举完所有可能性后 @B智能体 启动分析", members, [])
    assert [s["member_id"] for s in plan["steps"]] == ["A", "B"]
    with pytest.raises(DomainError):
        compile_plan("@AB 分析", [{"id": "A", "alias": "A"}], [])


def resume_task(client, execution):
    item = client.get("/api/conversations/" + execution["conversation_id"]).json()
    current = next(e for e in item["executions"] if e["id"] == execution["id"])
    if (
        item["kind"] == "workspace"
        and item["stage"] != "running"
        and current["status"] in ("paused", "pause_requested", "queued")
    ):
        response = client.post(
            "/api/conversations/" + item["id"] + "/stage",
            json={"stage": "running", "expected_revision": item["revision"]},
            headers={"Idempotency-Key": "continue-" + execution["id"]},
        )
        assert response.status_code == 200, response.text
