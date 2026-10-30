import os
import time

import pytest

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from tests.test_scoped_resources import associate, task
from tests.test_task_stages import stage
from workbench.conversations.models import ConversationExecution, Message
from workbench.errors import DomainError
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.models import IssueRun
from workbench.runtime.providers import DemoProvider


@pytest.mark.asyncio
async def test_private_repair_is_proposed_then_version_checked_and_retried(
    client, database, settings, monkeypatch
):
    owner = role(client, "普通执行角色")
    target = task(client, owner)

    async def fail(_self, request):
        raise DomainError("fixture_failure", "已观察到的服务错误")

    monkeypatch.setattr(DemoProvider, "complete", fail)
    stage(client, target, "running")
    await pump(database, settings)
    detail = client.get("/api/conversations/" + target["id"]).json()
    execution = detail["executions"][0]
    step_key = execution["steps"][0]["key"]
    assert execution["status"] == "failed"
    observer = role(client, "任意名称的诊断者", ["tasks.inspect", "tasks.repair"])
    grant(client, observer, ["tasks.inspect", "tasks.repair"])
    source = private(client, observer)
    case = associate(client, source, observer, target, target_run_id=execution["run_id"])

    async def propose(_self, request):
        if request["actor_name"] == owner["name"]:
            return final("失败节点已重新执行，交付内容保留供检查。")
        if request["messages"][-1].get("role") == "tool":
            assert request["tool_receipts"][-1]["result"]["status"] == "proposed"
            return final("仅提出局部重试提案，等待用户决定；尚未验证修复。")
        return call_result(
            "cap_tasks_repair",
            {
                "case_id": case["id"],
                "action": "retry",
                "step_key": step_key,
                "reason": "重试已失败节点以检验是否为暂时故障",
            },
        )

    monkeypatch.setattr(DemoProvider, "complete", propose)
    assert send(client, source, case_ids=[case["id"]]).status_code == 202
    await pump(database, settings)
    plans = client.get("/api/repair-plans", params={"source_conversation_id": source["id"]}).json()
    assert len(plans) == 1 and plans[0]["status"] == "proposed"
    applied = client.post(
        "/api/repair-plans/" + plans[0]["id"] + "/decision",
        json={"expected_revision": 1, "decision": "approve"},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["result"]["validation"] == "pending"
    await pump(database, settings)
    with database.transaction() as db:
        assert db.get(ConversationExecution, execution["id"]).status == "succeeded"
        run = db.get(IssueRun, execution["run_id"])
        assert run.used_calls == 2
    observed = client.get(
        "/api/repair-plans", params={"source_conversation_id": source["id"]}
    ).json()[0]
    assert observed["result"]["observed_execution_status"] == "succeeded"
    assert observed["result"]["validation"] == "state_observed"


def test_cleanup_preserves_referenced_and_recent_blobs_and_detects_changes(
    client, database, settings
):
    store = ArtifactStore(settings.resolved_artifact_dir())
    _hash, referenced = store.write("must preserve")
    _hash, orphan = store.write("safe old orphan")
    _hash, recent = store.write("recent unpublished")
    old = time.time() - 8 * 86400
    for key in (referenced, orphan):
        os.utime(store.root / key, (old, old))
    agent = role(client)
    source = private(client, agent)
    with database.transaction() as db:
        db.add(
            Message(conversation_id=source["id"], role="user", author_name="我", content=referenced)
        )
    preview = client.get("/api/storage/cleanup-preview").json()
    assert [c["key"] for c in preview["candidates"]] == [orphan]
    os.utime(store.root / orphan, (old + 1, old + 1))
    assert (
        client.post(
            "/api/storage/cleanup", json={"inventory_hash": preview["inventory_hash"]}
        ).status_code
        == 409
    )
    current = client.get("/api/storage/cleanup-preview").json()
    result = client.post("/api/storage/cleanup", json={"inventory_hash": current["inventory_hash"]})
    assert result.status_code == 200 and result.json()["removed"] == 1
    assert (
        (store.root / referenced).exists()
        and (store.root / recent).exists()
        and not (store.root / orphan).exists()
    )
