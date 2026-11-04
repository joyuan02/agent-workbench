import asyncio
import json
from uuid import uuid4

import pytest
from pydantic import SecretStr

from tests.test_conversations import finish, send, space
from workbench.assurance.runtime import validate_report
from workbench.assurance.schemas import WorkSubmission
from workbench.errors import DomainError
from workbench.runtime.results import ModelResult
from workbench.worker import Worker


@pytest.mark.asyncio
async def test_pairwise_evaluation_generates_outputs_without_task_messages(
    client, database, settings
):
    item = space(client, names=("A",))
    original = send(client, item, "比较固定事实下的分析")
    await finish(database, settings, [original["id"]])
    before = client.get(f"/api/conversations/{item['id']}").json()
    role = next(a for a in client.get("/api/agents").json() if a["id"] == before["owner_agent_id"])
    old_id = role["version_id"]
    updated = client.post(
        f"/api/agents/{role['id']}/versions",
        json={
            "name": role["name"],
            "description": role["description"],
            "expected_revision": role["revision"],
            "config": {**role["config"], "sop": ["核对给定材料再交付"]},
        },
    )
    assert updated.status_code == 201, updated.text
    response = client.post(
        f"/api/assurance/conversations/{item['id']}/comparisons",
        json={
            "execution_id": original["id"],
            "agent_version_ids": [old_id, updated.json()["version_id"]],
        },
        headers={"Idempotency-Key": "paired"},
    )
    assert response.status_code == 202, response.text
    worker = Worker(database, settings)
    try:
        for _ in range(100):
            await worker.tick()
            results = client.get(f"/api/assurance/conversations/{item['id']}/comparisons").json()
            if all(c["status"] in {"succeeded", "failed"} for c in results[0]["candidates"]):
                await asyncio.gather(*worker.tasks)
                break
            await asyncio.sleep(0.02)
        assert all(c["status"] == "succeeded" and c["body"] for c in results[0]["candidates"]), [
            (c["status"], c["error"]) for c in results[0]["candidates"]
        ]
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)
    after = client.get(f"/api/conversations/{item['id']}").json()
    assert [m["id"] for m in after["messages"]] == [m["id"] for m in before["messages"]]


@pytest.mark.asyncio
async def test_automatic_review_is_a_new_node_and_stops_at_real_evidence(
    client, database, settings, monkeypatch
):
    settings.model_api_key = SecretStr("test-local-only")
    settings.model_name = "fixture-model"
    config = {
        "instructions": "核对原文，保留待验证项",
        "sop": ["交付成果"],
        "skill_version_ids": [],
        "work_contract": {"mode": "required"},
        "model": {
            "provider": "configured",
            "model": "fixture-model",
            "temperature": 0,
            "max_output_tokens": 2000,
        },
    }
    role = client.post("/api/agents", json={"name": "复核测试角色", "config": config}).json()
    item = client.post(
        "/api/conversations",
        json={
            "kind": "workspace",
            "title": "自动复核试验",
            "owner_agent_id": role["id"],
            "members": [{"agent_version_id": role["version_id"], "alias": "分析人"}],
        },
    ).json()
    work_path = f"/api/assurance/conversations/{item['id']}"
    notebook = client.get(work_path).json()["notebook"]["data"]
    notebook.update(auto_review=True, review_agent_id=role["id"], revision_agent_id=role["id"])
    saved = client.put(work_path + "/notebook", json={"expected_revision": 0, "data": notebook})
    assert saved.status_code == 200, saved.text

    async def complete(_self, request):
        if not request.get("tool_receipts"):
            name, args = "workbench_prepare_work", {"approach": "核对来源再交付", "skills": []}
        else:
            review = "独立复核" in request["goal"]
            name = "workbench_submit_work"
            args = {
                "body": "并发实测仍待验证"
                if review
                else "草案：估算65分钟制作，必须经并发试教验证。",
                "outcome": "needs_evidence" if review else "ready",
                "questions": [
                    {
                        "key": "Q1",
                        "claim": "并发时长",
                        "question": "六组并发是否可行？",
                        "original": "估算65分钟",
                        "status": "pending_verification",
                        "blocks_stage": "交付",
                    }
                ]
                if review
                else [],
            }
        call = {"id": "call-" + uuid4().hex, "name": name, "arguments": args}
        return ModelResult(
            "",
            {},
            "fixture",
            tool_calls=(call,),
            continuation=(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)},
                        }
                    ],
                },
            ),
        )

    monkeypatch.setattr("workbench.runtime.providers.ConfiguredProvider.complete", complete)
    original = send(client, item, "按给定预算和课堂时长制定试教方案")
    await finish(database, settings, [original["id"]])
    worker = Worker(database, settings)
    try:
        children = []
        for _ in range(200):
            await worker.tick()
            children = client.get(f"/api/conversations/{item['id']}/navigation").json()["children"]
            if (
                children
                and children[0]["execution_status"] in {"succeeded", "failed"}
                and all(t.done() for t in worker.tasks)
            ):
                await worker.tick()
                break
            await asyncio.sleep(0.02)
        assert len(children) == 1, client.get(work_path).json()
        child = children[0]
        assert child["execution_status"] == "succeeded", client.get(
            f"/api/conversations/{child['id']}"
        ).json()
        review = client.get(f"/api/assurance/conversations/{child['id']}").json()
        assert review["executions"][0]["steps"][0]["followup"]["status"] == "needs_evidence", review
        assert (
            len(client.get(f"/api/conversations/{item['id']}/navigation").json()["children"]) == 1
        )
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_completed_records_do_not_starve_older_pending_followup(client, database, settings):
    from sqlalchemy import select

    from workbench.assurance.followups import reconcile
    from workbench.assurance.models import WorkRecord
    from workbench.conversations.models import ConversationExecution
    from workbench.runtime.models import IssueRun, RunStep

    item = space(client, names=("A",))
    execution = send(client, item, "用于调度窗口回归")
    await finish(database, settings, [execution["id"]])
    with database.transaction() as db:
        completed = db.get(ConversationExecution, execution["id"])
        source = db.scalar(
            select(RunStep).join(IssueRun).where(IssueRun.workflow_run_id == completed.workflow_id)
        )
        pending = WorkRecord(step_id=source.id, created_at=1, data={})
        db.add(pending)
        later = [
            RunStep(
                issue_run_id=source.issue_run_id,
                key=f"processed-{i}",
                ordinal=i + 10,
                slot=source.slot,
                phase="reply",
                status="succeeded",
            )
            for i in range(151)
        ]
        db.add_all(later)
        db.flush()
        db.add_all(
            [
                WorkRecord(
                    step_id=step.id,
                    created_at=i + 100,
                    data={"followup": {"status": "not_enabled"}},
                )
                for i, step in enumerate(later)
            ]
        )
        db.flush()
        reconcile(db, settings)
        assert pending.data["followup"]["status"] == "not_enabled"


def test_model_cannot_close_external_verification_or_fake_skill_evidence():
    request = {
        "work_contract": {"mode": "required"},
        "work_context": {
            "notebook": {
                "data": {
                    "questions": [
                        {
                            "key": "Q1",
                            "question": "并发试教？",
                            "status": "pending_verification",
                            "requires_external": True,
                        }
                    ]
                }
            }
        },
    }
    with pytest.raises(DomainError, match="现实验证"):
        validate_report(
            request,
            WorkSubmission(
                body="相信可行",
                outcome="ready",
                questions=[
                    {"key": "Q1", "question": "并发试教？", "status": "closed", "basis": "相信可行"}
                ],
            ),
        )
    with pytest.raises(DomainError, match="方法应用依据"):
        validate_report(
            {"work_contract": {"mode": "required"}},
            WorkSubmission(
                body="正文",
                outcome="ready",
                skill_results=[
                    {"skill_id": "skill", "status": "applied", "evidence": "未出现的证据"}
                ],
            ),
            {"skills": [{"skill_id": "skill", "use": True}]},
        )
