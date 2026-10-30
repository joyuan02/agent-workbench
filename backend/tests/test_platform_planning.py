import json

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.models import CapabilityOperation
from workbench.planning.service import PlanningArgs, perform
from workbench.runtime.models import IssueRun, RunStep
from workbench.runtime.providers import DemoProvider

DOCS = {"task_plan.md": "计划完成", "findings.md": "有待核查", "progress.md": "尚未验收"}


@pytest.mark.asyncio
async def test_planning_persists_without_changing_real_state(
    client, database, settings, monkeypatch
):
    agent = role(client, "任意用户自建角色", ["task_planning"])
    grant(client, agent, ["task_planning"])
    item = private(client, agent)
    receipts = []

    async def complete(_self, request):
        if request["messages"][-1].get("role") != "tool":
            return call_result(
                "cap_task_planning",
                {
                    "action": "write",
                    "documents": DOCS,
                    "expected_revision": 0,
                },
                "write",
            )
        result = json.loads(request["messages"][-1]["content"])
        receipts.append(result)
        with database.transaction() as session:
            assert session.scalar(select(IssueRun)).status == "running"
        if len(receipts) == 1:
            return call_result("cap_task_planning", {"action": "read"}, "read")
        if len(receipts) == 2:
            assert result["documents"] == DOCS
            assert result["revision"] == 1 and result["authority"] == "notes_only"
            return call_result(
                "cap_task_planning",
                {
                    "action": "write",
                    "documents": DOCS,
                    "expected_revision": 0,
                },
                "stale",
            )
        assert result["status"] == "denied"
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    with database.transaction() as session:
        run = session.scalar(select(IssueRun))
        step = session.scalar(select(RunStep))
        operations = list(session.scalars(select(CapabilityOperation)))
        written = next(o for o in operations if o.call_id == "write")
        assert written.result["planning_record"]["revision"] == 1
        # Retrying an already committed operation cannot overwrite or increment it.
        assert (
            perform(
                session,
                run,
                step,
                written.id,
                PlanningArgs.model_validate(
                    {
                        "action": "write",
                        "documents": DOCS,
                        "expected_revision": 0,
                    }
                ),
            )["revision"]
            == 1
        )
        # Same run, another branch sees an empty notebook.
        from types import SimpleNamespace

        other = perform(session, run, SimpleNamespace(id="other-branch"), "unused", PlanningArgs())
        assert other["revision"] == 0
        assert all(value == "" for value in other["documents"].values())
        # A different run cannot recover the first run's notebook either.
        other_run = perform(
            session, SimpleNamespace(id="other-task"), step, "unused", PlanningArgs()
        )
        assert other_run["revision"] == 0


def test_planning_needs_agent_enablement_and_rejects_scope_selectors(client):
    agent = role(client)
    item = private(client, agent)
    assert send(client, item, execution={"capability_ids": ["task_planning"]}).status_code == 403
    for args in (
        {"action": "read", "run_id": "another-task"},
        {"action": "write", "documents": DOCS},
        {"action": "write", "expected_revision": 0, "documents": {"other.md": "x"}},
    ):
        with pytest.raises(ValidationError):
            PlanningArgs.model_validate(args)


@pytest.mark.asyncio
async def test_large_planning_record_can_be_read_from_frozen_source(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["task_planning"])
    grant(client, agent, ["task_planning"])
    item = private(client, agent)
    documents = {
        "task_plan.md": "A" * 12000,
        "findings.md": "B" * 12000,
        "progress.md": "C" * 11000 + "FULL-PROGRESS-END",
    }
    stage = 0

    async def complete(_self, request):
        nonlocal stage
        stage += 1
        if stage == 1:
            return call_result(
                "cap_task_planning",
                {
                    "action": "write",
                    "documents": documents,
                    "expected_revision": 0,
                },
            )
        result = json.loads(request["messages"][-1]["content"])
        if stage == 2:
            assert result["source_id"].startswith("capability:")
            assert "documents" not in result and "documents" not in result["planning_record"]
            return call_result(
                "workbench_read_context",
                {
                    "source_id": result["source_id"],
                    "start": 24000,
                    "length": 16000,
                },
                "page",
            )
        assert "FULL-PROGRESS-END" in result["text"]
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    assert stage == 3
    with database.transaction() as session:
        assert session.scalar(select(IssueRun)).status == "succeeded"


@pytest.mark.asyncio
async def test_parallel_steps_of_same_role_keep_real_planning_records_isolated(
    client, database, settings, monkeypatch
):
    import asyncio

    from workbench.conversations.models import Conversation

    agent = role(client, "自由创建的并行规划者", ["task_planning"])
    grant(client, agent, ["task_planning"])
    branches = ("BRANCH-ALPHA-PRIVATE", "BRANCH-BETA-PRIVATE")
    documents = {branch: {name: branch + ":" + name for name in DOCS} for branch in branches}
    response = client.post(
        "/api/conversations",
        json={
            "title": "同角色独立规划分支",
            "description": "分别记录计划与待核查事项，记录不代表实际验收完成。",
            "owner_agent_id": agent["id"],
            "run_settings": {
                "steps": [
                    {
                        "key": "branch-" + str(index),
                        "agent_id": agent["id"],
                        "instruction": branch,
                        "context_policy": {"mode": "strict"},
                    }
                    for index, branch in enumerate(branches)
                ]
            },
        },
    )
    assert response.status_code == 201, response.text
    item = response.json()
    started, written, read = set(), set(), set()
    both_started, both_written, both_read = asyncio.Event(), asyncio.Event(), asyncio.Event()
    scopes = {}

    async def complete(_self, request):
        payload = next(
            json.loads(message["content"])
            for message in request["messages"]
            if message.get("role") == "user"
        )
        branch = payload["my_step"]
        peer = next(value for value in branches if value != branch)
        assert peer not in json.dumps(request["messages"], ensure_ascii=False)
        assert peer not in json.dumps(request.get("context_sources", {}), ensure_ascii=False)
        receipts = request.get("tool_receipts", [])
        if not receipts:
            started.add(branch)
            if len(started) == 2:
                both_started.set()
            # A serialized scheduler cannot pass this barrier.
            await asyncio.wait_for(both_started.wait(), timeout=3)
            return call_result(
                "cap_task_planning",
                {
                    "action": "write",
                    "documents": documents[branch],
                    "expected_revision": 0,
                },
                "write",
            )
        result = json.loads(request["messages"][-1]["content"])
        assert result["documents"] == documents[branch]
        assert result["authority"] == "notes_only" and result["revision"] == 1
        scopes[branch] = result["scope"]
        if len(receipts) == 1:
            written.add(branch)
            if len(written) == 2:
                both_written.set()
            await asyncio.wait_for(both_written.wait(), timeout=3)
            with database.transaction() as session:
                run = session.get(IssueRun, result["scope"]["run_id"])
                assert run.status == "running"
                assert session.get(Conversation, item["id"]).stage == "running"
                assert not any(
                    step.status == "succeeded"
                    for step in session.scalars(
                        select(RunStep).where(RunStep.issue_run_id == run.id)
                    )
                )
            return call_result("cap_task_planning", {"action": "read"}, "read")
        read.add(branch)
        if len(read) == 2:
            both_read.set()
        await asyncio.wait_for(both_read.wait(), timeout=3)
        return final("当前分支独立计划已保存，待核查事项与验收证据分开记录。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    start = client.post(
        "/api/conversations/" + item["id"] + "/stage",
        json={"stage": "running", "expected_revision": item["revision"]},
        headers={"Idempotency-Key": "parallel-planning"},
    )
    assert start.status_code == 200, start.text
    await pump(database, settings)
    assert started == written == read == set(branches)
    assert scopes[branches[0]]["run_id"] == scopes[branches[1]]["run_id"]
    assert scopes[branches[0]]["step_id"] != scopes[branches[1]]["step_id"]
    with database.transaction() as session:
        runs = list(session.scalars(select(IssueRun)))
        assert len(runs) == 1 and runs[0].status == "succeeded"
        operations = list(session.scalars(select(CapabilityOperation)))
        assert len(operations) == 4 and all(o.status == "applied" for o in operations)
        for branch in branches:
            own = [o for o in operations if o.step_id == scopes[branch]["step_id"]]
            assert len(own) == 2
            assert all(o.result["documents"] == documents[branch] for o in own)
