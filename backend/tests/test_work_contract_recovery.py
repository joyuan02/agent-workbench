import json
from uuid import uuid4

import pytest
from pydantic import SecretStr

from tests.test_conversations import finish, send, space
from workbench.conversations.models import ConversationExecution
from workbench.runtime.results import ModelResult


def work_space(client, settings, name):
    settings.model_api_key = SecretStr("test-local-only")
    settings.model_name = "fixture-model"
    role = client.post(
        "/api/agents",
        json={
            "name": name,
            "config": {
                "instructions": "核对原文并按要求交付，保留未决问题",
                "sop": ["给出有依据的结论"],
                "work_contract": {"mode": "required"},
                "model": {
                    "provider": "configured",
                    "model": "fixture-model",
                    "temperature": 0,
                    "max_output_tokens": 2000,
                },
            },
        },
    ).json()
    item = client.post(
        "/api/conversations",
        json={
            "kind": "workspace",
            "title": name,
            "owner_agent_id": role["id"],
            "members": [{"agent_version_id": role["version_id"], "alias": "执行人"}],
        },
    ).json()
    return role, item


def tool(name, args):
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


@pytest.mark.asyncio
async def test_same_invalid_submission_stops_with_draft_instead_of_spending_all_rounds(
    client, database, settings, monkeypatch
):
    _role, item = work_space(client, settings, "重复检查问题")
    calls = []

    async def complete(_self, request):
        calls.append(request)
        return tool("workbench_submit_work", {"body": "待核对草稿", "outcome": "ready"})

    monkeypatch.setattr("workbench.runtime.providers.ConfiguredProvider.complete", complete)
    execution = send(client, item, "按原文交付")
    await finish(database, settings, [execution["id"]])
    current = client.get(f"/api/conversations/{item['id']}").json()["executions"][0]
    assert current["finish_reason"] == "work_no_progress", current
    assert len(calls) == 3
    report = client.get(f"/api/assurance/conversations/{item['id']}").json()
    step = report["executions"][0]["steps"][0]
    assert step["draft_available"]
    assert (
        client.get(f"/api/assurance/steps/{step['step_id']}/draft").json()["body"] == "待核对草稿"
    )


@pytest.mark.asyncio
async def test_reanalysis_keeps_original_user_facts_but_excludes_assistant_history(
    client, database, settings
):
    item = space(client, names=("A",))
    first = send(client, item, "预算是900元，必须保留这个给定值。", key="facts")
    await finish(database, settings, [first["id"]])
    second = send(client, item, "继续评议这些约束", key="analysis", context_mode="discussion")
    await finish(database, settings, [second["id"]])
    response = client.post(
        f"/api/assurance/conversations/{item['id']}/reanalyze",
        json={"execution_id": second["id"], "mode": "original"},
        headers={"Idempotency-Key": "user-facts"},
    )
    assert response.status_code == 202, response.text
    with database.transaction() as db:
        replay = db.get(ConversationExecution, response.json()["id"])
        assert replay.inputs["history"] and all(
            m["role"] == "user" for m in replay.inputs["history"]
        )
        assert any("900" in m["content"] for m in replay.inputs["history"])


@pytest.mark.asyncio
async def test_review_revision_then_parent_synthesis_preserves_history_and_does_not_restart_loop(
    client, database, settings, monkeypatch
):
    import asyncio

    from workbench.worker import Worker

    role, item = work_space(client, settings, "父子闭环")
    work = f"/api/assurance/conversations/{item['id']}"
    book = client.get(work).json()["notebook"]["data"]
    book.update(
        auto_review=True,
        review_agent_id=role["id"],
        revision_agent_id=role["id"],
        max_review_cycles=1,
    )
    assert (
        client.put(work + "/notebook", json={"expected_revision": 0, "data": book}).status_code
        == 200
    )

    async def complete(_self, request):
        if not request.get("tool_receipts"):
            return tool("workbench_prepare_work", {"approach": "对照原文后交付", "skills": []})
        goal = request["goal"]
        review = "独立复核" in goal
        revision = "问题修订" in goal
        final = "整理本任务的新成果" in goal
        q = {
            "key": "Qfix",
            "claim": "方案",
            "original": "草案",
            "question": "需要给出修订依据",
            "blocks_stage": "交付",
            "status": "needs_revision" if review else "closed",
            "basis": "已提供修订依据" if not review else "缺少说明",
        }
        return tool(
            "workbench_submit_work",
            {
                "body": "需要修订"
                if review
                else "修订方案已提供依据"
                if revision
                else "最终方案已核对"
                if final
                else "草案",
                "outcome": "ready",
                "questions": [q] if (review or revision or final) else [],
            },
        )

    monkeypatch.setattr("workbench.runtime.providers.ConfiguredProvider.complete", complete)
    original = send(client, item, "按约束产出初稿")
    await finish(database, settings, [original["id"]])
    worker = Worker(database, settings)
    try:
        for _ in range(250):
            await worker.tick()
            report = client.get(work).json()
            if report["revision_choices"] and all(t.done() for t in worker.tasks):
                break
            await asyncio.sleep(0.02)
        assert report["revision_choices"], report
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)
    candidate = report["revision_choices"][0]["id"]
    response = client.post(
        work + "/finalize-revision",
        json={"artifact_id": candidate, "expected_revision": report["notebook"]["revision"]},
        headers={"Idempotency-Key": "finalize"},
    )
    assert response.status_code == 202, response.text
    await finish(database, settings, [response.json()["id"]])
    final = client.get(work).json()
    assert final["executions"][0]["status"] == "succeeded", final["executions"][0]
    assert final["executions"][0]["steps"][0]["followup"]["status"] == "finalized"
    detail = client.get(f"/api/conversations/{item['id']}").json()
    assert len([m for m in detail["messages"] if m["artifact_id"]]) == 2
    assert any("最终方案已核对" in m["content"] for m in detail["messages"])
