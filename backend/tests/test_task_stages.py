import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests
from workbench.conversations.models import ConversationExecution, TaskCycle
from workbench.runtime.models import IssueRun
from workbench.runtime.providers import ModelResult
from workbench.worker import Worker


def role(client, name):
    response = client.post(
        "/api/agents", json={"name": name, "config": {"instructions": "完成明确分配的职责"}}
    )
    assert response.status_code == 201, response.text
    return response.json()


def task(client, owner, description="形成方案", **extra):
    response = client.post(
        "/api/conversations",
        json={
            "title": "阶段测试",
            "description": description,
            "owner_agent_id": owner["id"],
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def detail(client, item):
    return client.get("/api/conversations/" + item["id"]).json()


def stage(client, item, target, key=None):
    current = detail(client, item)
    response = client.post(
        "/api/conversations/" + item["id"] + "/stage",
        json={"stage": target, "expected_revision": current["revision"]},
        headers={"Idempotency-Key": key or target + "-" + str(current["revision"])},
    )
    assert response.status_code == 200, response.text
    return response.json()


def message(client, item, content, key="draft", **extra):
    response = client.post(
        "/api/conversations/" + item["id"] + "/messages",
        json={"content": content, **extra},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    return response.json()


async def tick_until(worker, predicate):
    for _ in range(300):
        await worker.tick()
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("worker did not reach expected boundary")


@pytest.mark.asyncio
async def test_prepared_and_review_messages_wait_for_start(client, database, settings, monkeypatch):
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        return ModelResult("RESULT", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, role(client, "负责人"))
    draft = message(client, item, "先记录要求")
    assert draft["status"] == "draft"
    worker = Worker(database, settings)
    await worker.tick()
    assert not worker.tasks and not calls
    assert detail(client, item)["stage"] == "prepare"
    stage(client, item, "running")
    await finish(database, settings, [draft["id"]])
    assert calls == ["负责人"] and detail(client, item)["stage"] == "review"
    review = message(client, item, "补充修改", key="review")
    await worker.tick()
    assert review["status"] == "draft" and calls == ["负责人"]
    stage(client, item, "running", "continue")
    await finish(database, settings, [review["id"]])
    assert calls == ["负责人", "负责人"]


@pytest.mark.asyncio
async def test_owner_hands_off_to_unselected_library_role_and_preview_is_readonly(
    client, database, settings
):
    owner, reviewer = role(client, "起草者"), role(client, "审查者")
    item = task(client, owner, "先完成草案，完成后 @审查者 检查")
    preview = client.post(
        "/api/conversations/" + item["id"] + "/plan", json={"content": item["description"]}
    )
    assert preview.status_code == 200, preview.text
    assert [s["name"] for s in preview.json()["steps"]] == ["起草者", "审查者"]
    assert len(detail(client, item)["members"]) == 1
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    await finish(database, settings, [execution["id"]])
    assert [m["author_name"] for m in detail(client, item)["messages"]] == [
        "我",
        "起草者",
        "审查者",
    ]
    assert reviewer["id"] in {m["agent_id"] for m in detail(client, item)["members"]}


def test_stable_mentions_survive_rename_duplicate_names_and_utf16(client):
    owner = role(client, "初始负责人")
    role(client, "同名")
    target = role(client, "同名")
    content = "🧩 先形成方案，完成后 @同名 审查"
    start = len(content[: content.index("@")].encode("utf-16-le")) // 2
    refs = [{"agent_id": target["id"], "start": start, "end": start + 3, "text": "@同名"}]
    item = task(client, owner, content, description_mentions=refs)
    renamed = client.post(
        "/api/agents/" + target["id"] + "/versions",
        json={"name": "改名审查员", "expected_revision": 1, "config": target["config"]},
    )
    assert renamed.status_code == 201, renamed.text
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    assert [s["name"] for s in execution["steps"]] == ["初始负责人", "改名审查员"]
    bad = client.post(
        "/api/conversations/" + item["id"] + "/plan",
        json={"content": "@同名 审查", "mentions": [{**refs[0], "start": 0, "end": 999}]},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "mention_range"


def test_quoted_email_and_reference_mentions_cannot_invite_roles(client):
    owner = role(client, "唯一执行者")
    role(client, "仅供参考")
    item = task(client, owner)
    content = "参考 @仅供参考 的职责。邮件 a@example.com。\n> @不存在 执行\n```\n@不存在 执行\n```"
    result = client.post("/api/conversations/" + item["id"] + "/plan", json={"content": content})
    assert result.status_code == 200, result.text
    assert [s["name"] for s in result.json()["steps"]] == ["唯一执行者"]
    assert len(detail(client, item)["members"]) == 1


def test_start_drag_and_retry_key_create_exactly_one_execution(client):
    item = task(client, role(client, "幂等负责人"))
    payload = {"stage": "running", "expected_revision": item["revision"]}

    def start(index):
        response = client.post(
            "/api/conversations/" + item["id"] + "/stage",
            json=payload,
            headers={"Idempotency-Key": "start-" + str(index)},
        )
        assert response.status_code == 200, response.text

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(start, range(8)))
    current = detail(client, item)
    assert len(current["executions"]) == 1
    stage(client, item, "review")
    response = client.post(
        "/api/conversations/" + item["id"] + "/stage",
        json=payload,
        headers={"Idempotency-Key": "start-0"},
    )
    assert response.status_code == 200
    assert detail(client, item)["stage"] == "review"
    assert len(detail(client, item)["executions"]) == 1


@pytest.mark.asyncio
async def test_drag_out_during_call_stops_next_step_and_resume_does_not_repeat(
    client, database, settings, monkeypatch
):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        if request["actor_name"] == "暂停起草者":
            entered.set()
            await release.wait()
        return ModelResult("SAVED-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner = role(client, "暂停起草者")
    role(client, "暂停审查者")
    item = task(client, owner, "先起草，完成后 @暂停审查者 审查")
    stage(client, item, "running")
    execution = detail(client, item)["executions"][0]
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    stage(client, item, "review")
    release.set()
    await tick_until(
        worker, lambda: bool(detail(client, item)["executions"][0]["status"] == "paused")
    )
    assert calls == ["暂停起草者"]
    assert (
        client.post(
            "/api/conversation-executions/" + execution["id"] + "/actions",
            json={"action": "resume"},
        ).status_code
        == 409
    )
    stage(client, item, "running", "resume")
    await finish(database, settings, [execution["id"]])
    assert calls == ["暂停起草者", "暂停审查者"]
    assert detail(client, item)["stage"] == "review"


@pytest.mark.asyncio
async def test_task_budget_is_shared_by_queued_messages(client, database, settings, monkeypatch):
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        return ModelResult("result", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, role(client, "预算负责人"), run_settings={"max_calls": 1})
    first = message(client, item, "第一条")
    stage(client, item, "running")
    second = message(client, item, "第二条", "second")
    await finish(database, settings, [first["id"], second["id"]])
    assert len(calls) == 1
    with database.transaction() as db:
        cycle = db.scalar(select(TaskCycle).where(TaskCycle.conversation_id == item["id"]))
        assert cycle.used_calls == cycle.max_calls == 1
    assert (
        next(e for e in detail(client, item)["executions"] if e["id"] == second["id"])[
            "finish_reason"
        ]
        == "budget_exhausted"
    )


@pytest.mark.asyncio
async def test_submitted_plan_freezes_all_roles_and_new_tasks_follow_library(
    client, database, settings, monkeypatch
):
    entered, release = asyncio.Event(), asyncio.Event()

    async def complete(self, request):
        if request["actor_name"] == "版本起草者":
            entered.set()
            await release.wait()
        return ModelResult("完成", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    owner, reviewer = role(client, "版本起草者"), role(client, "版本审查者")
    item = task(client, owner, "先起草，完成后 @版本审查者 审查")
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    worker = Worker(database, settings)
    await tick_until(worker, entered.is_set)
    for agent in [owner, reviewer]:
        response = client.post(
            "/api/agents/" + agent["id"] + "/versions",
            json={
                "name": agent["name"],
                "expected_revision": 1,
                "config": {**agent["config"], "instructions": "LATEST-ROLE"},
            },
        )
        assert response.status_code == 201
    release.set()
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "succeeded")
    recorded = requests(database, eid)
    assert "LATEST-ROLE" not in recorded[0]["messages"][0]["content"]
    assert "LATEST-ROLE" not in recorded[1]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_scoped_autonomous_handoff_precedes_declared_successor(
    client, database, settings, monkeypatch
):
    owner, specialist, final = (
        role(client, "指派负责人"),
        role(client, "受邀专家"),
        role(client, "最终汇总"),
    )
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        if request["actor_name"] == owner["name"] and not any(
            m.get("role") == "tool" for m in request["messages"]
        ):
            assert "workbench_delegate_task" in {t["name"] for t in request["tools"]}
            args = {"agent_id": specialist["id"], "instruction": "检查本步骤的关键假设"}
            return ModelResult(
                "",
                {},
                "test",
                ({"id": "delegate-once", "name": "workbench_delegate_task", "arguments": args},),
                (
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "delegate-once",
                                "type": "function",
                                "function": {
                                    "name": "workbench_delegate_task",
                                    "arguments": json.dumps(args),
                                },
                            }
                        ],
                    },
                ),
            )
        return ModelResult("OUTPUT-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(
        client,
        owner,
        "先形成方案，完成后 @最终汇总 综合",
        run_settings={
            "allow_delegation": True,
            "delegate_agent_ids": [specialist["id"]],
            "max_calls": 8,
        },
    )
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    assert calls == [owner["name"], owner["name"], specialist["name"], final["name"]]
    assert "OUTPUT-受邀专家" in requests(database, eid)[-1]["messages"][-1]["content"]
    assert len(detail(client, item)["messages"]) == 4


@pytest.mark.asyncio
async def test_unavailable_owner_fails_start_atomically_and_manual_complete_does_not_execute(
    client, database, settings
):
    item = task(client, role(client, "手动完成负责人"))
    message(client, item, "不运行这条要求")
    stage(client, item, "completed")
    worker = Worker(database, settings)
    await worker.tick()
    assert not worker.tasks and detail(client, item)["stage"] == "completed"
    assert detail(client, item)["executions"][0]["status"] == "cancelled"
    no_owner = client.post("/api/conversations", json={"title": "未分配任务"}).json()
    response = client.post(
        "/api/conversations/" + no_owner["id"] + "/stage",
        json={"stage": "running", "expected_revision": no_owner["revision"]},
        headers={"Idempotency-Key": "missing-owner"},
    )
    assert response.status_code == 422
    assert detail(client, no_owner)["stage"] == "prepare"
    with database.transaction() as db:
        assert db.scalar(select(IssueRun).where(IssueRun.conversation_id == no_owner["id"])) is None
        assert (
            db.scalar(
                select(ConversationExecution).where(
                    ConversationExecution.conversation_id == no_owner["id"]
                )
            )
            is None
        )
