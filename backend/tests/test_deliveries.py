import json
import re

import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests
from tests.test_permissions import policy
from tests.test_task_stages import detail, role, stage, task
from workbench.errors import DomainError
from workbench.runtime.delivery_checks import receipt_only
from workbench.runtime.models import StepAttempt
from workbench.runtime.providers import ModelResult


@pytest.mark.parametrize(
    "text", ["已完成交付。", "已完成职责，等待后续交接。", "交接已完成，后续由策略专家处理。"]
)
def test_acknowledgement_is_not_a_delivery(text):
    assert receipt_only(text)
    assert not receipt_only(text, "只需回复已完成")


def test_short_answers_and_real_deliveries_are_allowed():
    for text in [
        "15",
        "证据不足，无法判断。",
        "已完成计算：20-5=15，分母20。",
        "## 策略\n已完成访谈，样本5人，其中3人明确提出提醒需求。",
    ]:
        assert not receipt_only(text)


@pytest.mark.asyncio
async def test_content_tool_ack_repair_keeps_one_canonical_body(
    client, database, settings, monkeypatch
):
    owner, other = role(client, "正文起草"), role(client, "正文审查")
    policy(client, owner)
    body = "## 候选策略 S1\n目标：保留低成本提醒。\n假设：未回复者的需求未知。\n计算：20-5=15；样本口径待确认。\n"
    counts = {}

    async def complete(self, request):
        name = request["actor_name"]
        counts[name] = counts.get(name, 0) + 1
        if name == other["name"]:
            return ModelResult("收到完整候选策略，证据仍需核实。", {}, "test")
        if counts[name] == 1:
            call = {"id": "read-library", "name": "workbench_list_agents", "arguments": {}}
            continuation = {
                "role": "assistant",
                "content": body,
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": call["name"], "arguments": "{}"},
                    }
                ],
            }
            return ModelResult(body, {}, "test", (call,), (continuation,))
        if counts[name] == 2:
            return ModelResult("已完成交付。", {}, "test")
        match = re.search(r"不含思考内容）：([a-f0-9-]{36})", request["messages"][0]["content"])
        assert match
        return ModelResult("[[publish_draft:" + match[1] + "]]", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(
        client,
        owner,
        "先提出方案，完成后 @正文审查 审查",
        run_settings={"max_calls": 8, "context_mode": "independent"},
    )
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    result = detail(client, item)
    assert result["executions"][0]["status"] == "succeeded"
    message = next(m for m in result["messages"] if m["author_name"] == owner["name"])
    assert message["content"] == body
    artifact = client.get("/api/artifacts/" + message["artifact_id"]).json()
    assert artifact["content"] == body
    assert client.get("/api/artifacts/" + artifact["id"] + "/download").content.decode() == body
    assert (
        body
        == json.loads(requests(database, eid)[-1]["messages"][-1]["content"])[
            "committed_upstream_artifacts"
        ][0]["content"]
    )
    assert counts == {owner["name"]: 3, other["name"]: 1}
    assert not any(
        t["name"] == "workbench_delegate_task" for t in requests(database, eid)[0]["tools"]
    )


@pytest.mark.asyncio
async def test_ack_only_stops_after_one_repair_without_dispatch(
    client, database, settings, monkeypatch
):
    owner = role(client, "空白负责人")
    role(client, "不能猜测的后继")
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        return ModelResult("已完成交付。", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, owner, "先生成方案，完成后 @不能猜测的后继 审查")
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    result = detail(client, item)
    assert calls == [owner["name"], owner["name"]]
    assert result["executions"][0]["finish_reason"] == "delivery_missing"
    assert not any(m["role"] == "assistant" for m in result["messages"])
    history = client.get(
        "/api/steps/" + result["executions"][0]["steps"][0]["id"] + "/deliveries"
    ).json()
    assert len(history["drafts"]) == 2 and not any(d["publishable"] for d in history["drafts"])


@pytest.mark.asyncio
async def test_optional_requirements_repair_once(client, database, settings, monkeypatch):
    owner = role(client, "自定义交付")
    updated = client.post(
        "/api/agents/" + owner["id"] + "/versions",
        json={
            "name": owner["name"],
            "expected_revision": 1,
            "config": {**owner["config"], "output_requirements": ["口径待确认"]},
        },
    )
    assert updated.status_code == 201
    n = 0

    async def complete(self, request):
        nonlocal n
        n += 1
        return ModelResult("## 方案\n请访谈5人。" + ("口径待确认" if n > 1 else ""), {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(client, updated.json())
    stage(client, item, "running")
    eid = detail(client, item)["executions"][0]["id"]
    await finish(database, settings, [eid])
    assert detail(client, item)["executions"][0]["status"] == "succeeded" and n == 2


@pytest.mark.asyncio
async def test_restore_versions_staleness_and_retry_keep_original_inputs(
    client, database, settings, monkeypatch
):
    owner = role(client, "版本起草")
    reviewer = role(client, "版本审查")
    fail = True

    async def complete(self, request):
        if request["actor_name"] == reviewer["name"] and fail:
            raise DomainError("provider_connection", "无法连接", 502)
        return ModelResult(
            "V1-original" if request["actor_name"] == owner["name"] else "基于原版进行审查",
            {},
            "test",
        )

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(
        client,
        owner,
        "先起草，完成后 @版本审查 审查",
        run_settings={"max_calls": 12, "context_mode": "independent"},
    )
    stage(client, item, "running")
    ex = detail(client, item)["executions"][0]
    await finish(database, settings, [ex["id"]])
    result = detail(client, item)
    old = next(m for m in result["messages"] if m["author_name"] == owner["name"])
    with database.transaction() as db:
        original = db.scalar(select(StepAttempt).where(StepAttempt.step_id == old["step_id"]))
        draft = StepAttempt(
            step_id=old["step_id"],
            number=2,
            status="tool_calls",
            request=original.request,
            response="V2-restored-candidate",
            usage={},
        )
        db.add(draft)
        db.flush()
        aid = draft.id
    url = "/api/steps/" + old["step_id"] + "/deliveries/restore"
    data = {"attempt_id": aid, "expected_artifact_id": old["artifact_id"]}
    restored = client.post(url, json=data, headers={"Idempotency-Key": "restore"})
    assert restored.status_code == 200, restored.text
    new = restored.json()
    assert new["version"] == 2 and new["supersedes_id"] == old["artifact_id"]
    assert (
        client.post(url, json=data, headers={"Idempotency-Key": "restore"}).json()["id"]
        == new["id"]
    )
    assert client.post(url, json=data, headers={"Idempotency-Key": "stale"}).status_code == 409
    assert client.get("/api/artifacts/" + old["artifact_id"]).json()["content"] == "V1-original"
    assert (
        client.get("/api/artifacts/" + new["id"] + "/download").content.decode()
        == "V2-restored-candidate"
    )
    fail = False
    retry = client.post(
        "/api/conversation-executions/" + ex["id"] + "/actions",
        json={"action": "retry"},
        headers={"Idempotency-Key": "retry"},
    )
    assert retry.status_code == 200, retry.text
    stage(client, item, "running", "resume")
    await finish(database, settings, [ex["id"]])
    final = detail(client, item)
    downstream = next(m for m in final["messages"] if m["author_name"] == reviewer["name"])
    assert downstream["delivery"]["stale_inputs"][0]["artifact_id"] == old["artifact_id"]
    last = requests(database, ex["id"])[-1]
    assert "V1-original" in str(last) and "V2-restored-candidate" not in str(last)
    assert len(final["executions"]) == 1


@pytest.mark.asyncio
async def test_complete_body_with_authorized_extra_handoff_needs_no_ack_round(
    client, database, settings, monkeypatch
):
    owner, invited, final = (
        role(client, "一次交付"),
        role(client, "额外核查"),
        role(client, "最后综合"),
    )
    calls = []

    async def complete(self, request):
        calls.append(request["actor_name"])
        if request["actor_name"] == owner["name"]:
            args = {"agent_id": invited["id"], "instruction": "核查假设"}
            call = {"id": "invite", "name": "workbench_delegate_task", "arguments": args}
            continuation = {
                "role": "assistant",
                "content": "## 候选S1\n仅有假设，需验证。",
                "tool_calls": [
                    {
                        "id": "invite",
                        "type": "function",
                        "function": {"name": call["name"], "arguments": json.dumps(args)},
                    }
                ],
            }
            return ModelResult(continuation["content"], {}, "test", (call,), (continuation,))
        return ModelResult("独立输出-" + request["actor_name"], {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    item = task(
        client,
        owner,
        "先起草，完成后 @最后综合 综合",
        run_settings={
            "allow_delegation": True,
            "delegate_agent_ids": [invited["id"]],
            "max_calls": 6,
        },
    )
    stage(client, item, "running")
    ex = detail(client, item)["executions"][0]
    await finish(database, settings, [ex["id"]])
    result = detail(client, item)
    assert result["executions"][0]["status"] == "succeeded"
    assert calls == [owner["name"], invited["name"], final["name"]]
    assert result["executions"][0]["used_calls"] == 3


@pytest.mark.asyncio
async def test_missing_legacy_upstream_is_stopped_before_model_call(
    client, database, settings, monkeypatch
):
    from workbench.runtime.artifacts import ArtifactStore
    from workbench.runtime.models import Artifact

    owner = role(client, "旧版来源")
    role(client, "不得补猜")
    calls = []
    item = task(client, owner, "先起草，完成后 @不得补猜 审查")

    async def complete(self, request):
        calls.append(request["actor_name"])
        return ModelResult("完整的候选正文", {}, "test")

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    # Pause after publication; a response arriving after a pause cannot publish.
    from workbench.runtime.executor import IssueExecutor

    original_publish = IssueExecutor._publish

    def publish_then_pause(self, lease, step_id, attempt_id, request, result, **kwargs):
        original_publish(self, lease, step_id, attempt_id, request, result, **kwargs)
        if request["actor_name"] == owner["name"]:
            stage(client, item, "review", "pause-after-source")

    monkeypatch.setattr(IssueExecutor, "_publish", publish_then_pause)
    stage(client, item, "running")
    ex = detail(client, item)["executions"][0]
    from tests.test_task_stages import tick_until
    from workbench.worker import Worker

    worker = Worker(database, settings)
    await tick_until(worker, lambda: detail(client, item)["executions"][0]["status"] == "paused")
    import asyncio

    await asyncio.gather(*worker.tasks)
    source = next(m for m in detail(client, item)["messages"] if m["artifact_id"])
    with database.transaction() as db:
        a = db.get(Artifact, source["artifact_id"])
        a.content_hash, a.storage_key = ArtifactStore(settings.resolved_artifact_dir()).write(
            "已完成交付。"
        )
    stage(client, item, "running", "resume-legacy")
    await finish(database, settings, [ex["id"]])
    assert calls == [owner["name"]]
    assert detail(client, item)["executions"][0]["finish_reason"] == "delivery_input_missing"
