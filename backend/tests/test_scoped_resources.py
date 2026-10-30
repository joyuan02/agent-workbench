import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.models import CapabilityOperation
from workbench.conversations.models import ConversationExecution, Message
from workbench.framework.context_policy import ContextPolicy, select_memory
from workbench.resources.models import DiagnosticCase, ServiceConnection, WebSource
from workbench.resources.research import public_url
from workbench.runtime.models import IssueRun, RunStep, StepAttempt
from workbench.runtime.providers import DemoProvider


def connection(client):
    result = client.post(
        "/api/service-connections",
        json={"name": "查询服务", "provider": "tavily", "api_key": "test-private-service-key"},
    )
    assert result.status_code == 201, result.text
    return result.json()


def task(client, agent):
    result = client.post(
        "/api/conversations",
        json={"title": "被观察任务", "owner_agent_id": agent["id"], "description": "交付完整方案"},
    )
    assert result.status_code == 201, result.text
    return result.json()


def associate(client, source, agent, target, **extra):
    result = client.post(
        "/api/diagnostic-cases",
        json={
            "source_conversation_id": source["id"],
            "agent_id": agent["id"],
            "target_conversation_id": target["id"],
            **extra,
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def test_connection_credentials_are_encrypted_and_revision_checked(client, database):
    item = connection(client)
    assert item["has_credential"] and "test-private-service-key" not in str(item)
    with database.transaction() as db:
        record = db.get(ServiceConnection, item["id"])
        assert "test-private-service-key" not in record.encrypted_credential
    response = client.patch(
        "/api/service-connections/" + item["id"],
        json={"name": "changed", "provider": "tavily", "expected_revision": 99},
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://127.0.0.1/x",
        "http://169.254.169.254/",
        "http://[::1]/",
        "https://user:password@example.com",
        "http://2130706433",
        "http://0x7f.0.0.1",
        "http://example.local",
    ],
)
def test_web_url_rejects_private_and_credential_targets(url):
    from workbench.errors import DomainError

    with pytest.raises(DomainError):
        public_url(url)


def test_strict_memory_respects_original_branch_after_owner_adoption():
    memory = {
        "document": {
            "requirements": [{"text": "用户硬性要求"}],
            "entries": [
                {
                    "id": "peer",
                    "scope": "task",
                    "branch_id": None,
                    "sources": ["s"],
                    "text": "同伴判断",
                },
                {"id": "user", "scope": "task", "sources": ["u"], "text": "用户资料"},
            ],
            "artifacts": [],
        },
        "sources": [
            {"id": "memory:s", "scope": "task", "branch_id": "step-A"},
            {"id": "memory:u", "scope": "task", "branch_id": None},
        ],
    }
    selected = select_memory(memory, ContextPolicy(mode="strict"), "step-B")
    assert [e["id"] for e in selected["document"]["entries"]] == ["user"]
    assert selected["document"]["requirements"] == memory["document"]["requirements"]
    opened = select_memory(
        memory, ContextPolicy(mode="strict", memory_entry_ids=["peer"]), "step-B"
    )
    assert [e["id"] for e in opened["document"]["entries"]] == ["peer"]


@pytest.mark.asyncio
async def test_private_inspection_is_bound_and_does_not_start_target(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["tasks.inspect"])
    grant(client, agent, ["tasks.inspect"])
    source, target = private(client, agent), task(client, agent)
    case = associate(client, source, agent, target)

    async def complete(_self, request):
        if request["messages"][-1].get("role") == "tool":
            value = json.loads(request["messages"][-1]["content"])
            assert value["status"] == "not_started"
            assert value["operation_status"] == "applied"
            return final("任务尚未开始；没有任何模型错误或唯一根因证据。")
        return call_result("cap_tasks_inspect", {"case_id": case["id"], "section": "summary"})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = send(client, source, case_ids=[case["id"]])
    assert response.status_code == 202, response.text
    await pump(database, settings)
    assert client.get("/api/conversations/" + target["id"]).json()["stage"] == "prepare"
    with database.transaction() as db:
        assert not db.scalar(select(IssueRun).where(IssueRun.conversation_id == target["id"]))
        message = db.scalar(
            select(Message).where(
                Message.conversation_id == source["id"], Message.role == "assistant"
            )
        )
        assert message.case_ids == [case["id"]]
        assert db.get(DiagnosticCase, case["id"]).used_reads == 1


def test_grant_cannot_move_to_another_private_chat_and_old_history_is_filtered(client, database):
    agent = role(client)
    source, other, target = private(client, agent), private(client, agent), task(client, agent)
    case = associate(client, source, agent, target)
    assert send(client, other, case_ids=[case["id"]]).status_code == 403
    with database.transaction() as db:
        db.add(
            Message(
                conversation_id=source["id"],
                role="assistant",
                author_name="观察者",
                content="CASE-PRIVATE-EVIDENCE",
                case_ids=[case["id"]],
            )
        )
    assert (
        client.post(
            "/api/diagnostic-cases/" + case["id"] + "/revoke",
            json={"expected_revision": case["revision"]},
        ).status_code
        == 200
    )
    response = send(client, source, context_mode="discussion")
    assert response.status_code == 202, response.text
    with database.transaction() as db:
        execution = db.get(ConversationExecution, response.json()["id"])
        assert "CASE-PRIVATE-EVIDENCE" not in str(execution.inputs)


@pytest.mark.asyncio
async def test_web_discovery_read_snapshot_and_citation(client, database, settings, monkeypatch):
    service = connection(client)
    agent = role(client, capabilities=["web.search", "web.read"])
    grant(client, agent, ["web.search", "web.read"])
    source = private(client, agent)
    calls = []

    async def external(_db, _config, _key, endpoint, body):
        calls.append(endpoint)
        if endpoint == "search":
            return {
                "results": [
                    {
                        "url": "https://example.com/evidence",
                        "title": "原始证据",
                        "content": "发现摘要",
                    }
                ],
                "usage": {"credits": 1},
            }
        return {
            "results": [
                {"url": "https://example.com/evidence", "raw_content": "保存的公开原文：结果为42。"}
            ],
            "usage": {"credits": 1},
        }

    async def complete(_self, request):
        receipts = request.get("tool_receipts", [])
        if not receipts:
            return call_result("cap_web_search", {"query": "查询证据"}, "search")
        if len(receipts) == 1:
            discovery = receipts[0]["result"]["results"][0]["source_id"]
            return call_result("cap_web_read", {"source_id": discovery}, "read")
        source_id = receipts[1]["result"]["source_id"]
        assert source_id in request["context_sources"]
        return final("经过正文读取，证据记录了结果为42。来源 " + source_id)

    monkeypatch.setattr("workbench.resources.research.tavily_request", external)
    monkeypatch.setattr(DemoProvider, "complete", complete)
    response = send(
        client,
        source,
        research={"mode": "search", "connection_id": service["id"], "require_evidence": True},
    )
    assert response.status_code == 202, response.text
    await pump(database, settings)
    assert calls == ["search", "extract"]
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.conversation_id == source["id"]))
        assert run.status == "succeeded", run.error
        assert len(list(db.scalars(select(WebSource)))) == 2
        attempts = list(
            db.scalars(
                select(StepAttempt)
                .join(RunStep)
                .where(RunStep.issue_run_id == run.id)
                .order_by(StepAttempt.number)
            )
        )
        assert len(attempts) == 3
        assert attempts[-1].request["context_manifest"]["sources"]


@pytest.mark.asyncio
async def test_diagnostic_access_does_not_allow_search_egress(
    client, database, settings, monkeypatch
):
    service = connection(client)
    agent = role(client, capabilities=["web.search", "tasks.inspect"])
    grant(client, agent, ["web.search", "tasks.inspect"])
    source, target = private(client, agent), task(client, agent)
    case = associate(client, source, agent, target)
    called = []

    async def external(*args):
        called.append(args)
        return {}

    async def complete(_self, request):
        if request.get("tool_receipts"):
            assert request["tool_receipts"][-1]["result"]["code"] == "web_egress"
            return final("诊断权限不包含对外查询资料的权限，未发送网络请求。")
        return call_result("cap_web_search", {"query": "内部日志片段"})

    monkeypatch.setattr("workbench.resources.research.tavily_request", external)
    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert (
        send(
            client,
            source,
            case_ids=[case["id"]],
            research={"mode": "search", "connection_id": service["id"]},
        ).status_code
        == 202
    )
    await pump(database, settings)
    assert not called
    with database.transaction() as db:
        operation = db.scalar(select(CapabilityOperation))
        assert operation.status == "denied"
