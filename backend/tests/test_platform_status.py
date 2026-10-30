import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from tests.test_scoped_resources import associate, task
from workbench.capabilities.models import CapabilityOperation
from workbench.resources.models import DiagnosticCase
from workbench.runtime.models import IssueRun
from workbench.runtime.providers import DemoProvider


@pytest.mark.asyncio
async def test_current_status_uses_real_records_and_granted_case_summary(
    client, database, settings, monkeypatch
):
    agent = role(client, "用户自己的指南角色", ["task_status"])
    grant(client, agent, ["task_status"])
    source, target = private(client, agent), task(client, agent)
    case = associate(client, source, agent, target)
    count = 0

    async def complete(_self, request):
        nonlocal count
        count += 1
        if count == 1:
            return call_result("cap_task_status", {}, "own")
        value = json.loads(request["messages"][-1]["content"])
        if count == 2:
            assert value["status"] == "running"
            assert value["authority"] == "runtime_records"
            assert value["scope"] == "current_step" and "steps" not in value
            return call_result("cap_task_status", {"case_id": case["id"]}, "granted")
        assert value["status"] == "not_started" and value["stage"] == "prepare"
        assert "documents" not in value and "acceptance" in value
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, source, case_ids=[case["id"]]).status_code == 202
    await pump(database, settings)
    assert count == 3
    with database.transaction() as session:
        assert session.get(DiagnosticCase, case["id"]).used_reads == 1
        assert not session.scalar(select(IssueRun).where(IssueRun.conversation_id == target["id"]))


@pytest.mark.asyncio
async def test_status_cannot_guess_unbound_case_or_pass_run_selector(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["task_status"])
    grant(client, agent, ["task_status"])
    source, target = private(client, agent), task(client, agent)
    case = associate(client, source, agent, target)
    calls = 0

    async def complete(_self, request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return call_result("cap_task_status", {"case_id": case["id"]}, "unbound")
        value = json.loads(request["messages"][-1]["content"])
        assert value["status"] == "denied"
        assert "title" not in value
        if calls == 2:
            return call_result("cap_task_status", {"run_id": "guess-other-task"}, "selector")
        return final()

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, source).status_code == 202
    await pump(database, settings)
    assert calls == 3
    with database.transaction() as session:
        assert session.get(DiagnosticCase, case["id"]).used_reads == 0
        assert all(o.status == "denied" for o in session.scalars(select(CapabilityOperation)))
