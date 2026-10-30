import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import final, private, role, send
from tests.test_scoped_resources import connection
from workbench.capabilities.models import CapabilityOperation
from workbench.errors import DomainError
from workbench.resources.models import WebRequestAttempt, WebSource
from workbench.runtime.models import Artifact, IssueRun
from workbench.runtime.providers import DemoProvider, ModelResult


def batch(names_and_arguments):
    calls = tuple(
        {"id": "batch-" + str(i), "name": name, "arguments": args}
        for i, (name, args) in enumerate(names_and_arguments)
    )
    return ModelResult(
        "",
        {},
        "demo",
        calls,
        (
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": __import__("json").dumps(c["arguments"]),
                        },
                    }
                    for c in calls
                ],
            },
        ),
    )


def research_case(client):
    service = connection(client)
    actor = role(client, capabilities=["web.search", "web.read"])
    return private(client, actor), service


def install_search(monkeypatch, count=6, failure=None):
    sent = []
    active = [0, 0]

    async def external(_db, _config, _key, endpoint, body):
        sent.append((endpoint, body))
        active[0] += 1
        active[1] = max(active)
        await asyncio.sleep(0.01)
        active[0] -= 1
        if failure:
            raise failure
        if endpoint == "extract":
            return {"results": [{"url": body["urls"][0], "raw_content": "自制真实正文42"}]}
        return {
            "results": [
                {
                    "url": "https://example.com/" + body["query"],
                    "title": "自制来源",
                    "content": "发现摘要",
                }
            ],
            "usage": {"credits": 1},
        }

    async def complete(_self, request):
        if not request.get("tool_receipts"):
            return batch([("cap_web_search", {"query": "fixture-" + str(i)}) for i in range(count)])
        return final("自制响应只用于核对真实工具结果，不声称电商销量已核实。")

    monkeypatch.setattr("workbench.resources.research.tavily_request", external)
    monkeypatch.setattr(DemoProvider, "complete", complete)
    return sent, active


@pytest.mark.asyncio
async def test_six_searches_are_dispatched_in_bounded_batches_not_denied(
    client, database, settings, monkeypatch
):
    room, service = research_case(client)
    sent, active = install_search(monkeypatch)
    result = send(client, room, research={"mode": "search", "connection_id": service["id"]})
    assert result.status_code == 202
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        assert run.status == "succeeded", run.error
        requests = list(db.scalars(select(WebRequestAttempt)))
        assert len(requests) == 6 and all(r.state == "succeeded" for r in requests)
        assert len(list(db.scalars(select(WebSource)))) == 6
    assert len(sent) == 6 and active[1] <= 3
    execution = client.get("/api/conversations/" + room["id"]).json()["executions"][0]
    assert execution["research_summary"]["search_attempts"] == 6
    assert execution["research_summary"]["reported_credits"] == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [2, 3])
async def test_custom_limit_preserves_partial_results_and_continues_only_pending(
    client, database, settings, monkeypatch, limit
):
    room, service = research_case(client)
    sent, _ = install_search(monkeypatch)
    result = send(
        client,
        room,
        research={
            "mode": "search",
            "connection_id": service["id"],
            "budget_mode": "custom",
            "max_searches": limit,
            "max_searches_per_step": limit,
        },
    )
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        assert run.status == "paused" and run.finish_reason == "web_search_protection"
        old_ids = {r.id for r in db.scalars(select(WebRequestAttempt))}
        assert len(old_ids) == limit
        assert len(list(db.scalars(select(WebSource)))) == limit
    assert len(sent) == limit
    for number in range(4):
        detail = client.get("/api/conversations/" + room["id"]).json()
        execution = detail["executions"][0]
        if execution["status"] == "succeeded":
            break
        assert execution["can_continue"]
        path = "/api/conversation-executions/" + result.json()["id"] + "/actions"
        headers = {"Idempotency-Key": "continue-" + str(number)}
        first = client.post(path, json={"action": "continue"}, headers=headers)
        assert first.status_code == 200, first.text
        assert (
            client.post(path, json={"action": "continue"}, headers=headers).json()["id"]
            == first.json()["id"]
        )
        await pump(database, settings)
    assert len(sent) == 6 and len({body["query"] for _, body in sent}) == 6
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        assert old_ids <= {r.id for r in db.scalars(select(WebRequestAttempt))}
        assert not any(o.result.get("code") for o in db.scalars(select(CapabilityOperation)))


@pytest.mark.asyncio
async def test_cached_read_uses_no_second_dispatch_or_custom_slot(
    client, database, settings, monkeypatch
):
    from tests.test_framework import call_result

    room, service = research_case(client)
    sent, _ = install_search(monkeypatch, 1)

    async def complete(_self, request):
        receipts = request.get("tool_receipts", [])
        if not receipts:
            return call_result("cap_web_search", {"query": "cache"}, "search")
        if len(receipts) < 3:
            return call_result(
                "cap_web_read",
                {"source_id": receipts[0]["result"]["results"][0]["source_id"]},
                "read-" + str(len(receipts)),
            )
        assert receipts[-1]["result"]["cached"]
        return final("来源已从保存正文复用；缓存没有产生第二次联网请求。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    send(
        client,
        room,
        research={
            "mode": "search",
            "connection_id": service["id"],
            "budget_mode": "custom",
            "max_reads": 1,
            "max_reads_per_step": 1,
        },
    )
    await pump(database, settings)
    assert [s[0] for s in sent] == ["search", "extract"]
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        assert len(list(db.scalars(select(WebRequestAttempt)))) == 2
    summary = client.get("/api/conversations/" + room["id"]).json()["executions"][0][
        "research_summary"
    ]
    assert summary["cached_reads"] == 1 and summary["read_attempts"] == 1


@pytest.mark.asyncio
async def test_provider_failure_is_not_published_as_a_completed_offline_answer(
    client, database, settings, monkeypatch
):
    room, service = research_case(client)
    install_search(
        monkeypatch,
        1,
        DomainError(
            "web_provider",
            "自制服务错误",
            502,
            details={"outcome_known": True, "request_sent": True},
        ),
    )
    send(client, room, research={"mode": "search", "connection_id": service["id"]})
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        assert run.status == "paused" and run.finish_reason == "web_verification_incomplete"
        assert db.scalar(select(Artifact)) is None
    detail = client.get("/api/conversations/" + room["id"]).json()
    assert not any(m["role"] == "assistant" for m in detail["messages"])
    assert detail["executions"][0]["research_summary"]["status"] == "incomplete"


@pytest.mark.asyncio
async def test_unknown_send_does_not_repeat_after_continue(client, database, settings, monkeypatch):
    room, service = research_case(client)
    sent, _ = install_search(
        monkeypatch,
        1,
        DomainError("web_request_unknown", "自制发送结果未知", details={"request_sent": True}),
    )
    result = send(client, room, research={"mode": "search", "connection_id": service["id"]})
    await pump(database, settings)
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "paused"
        assert db.scalar(select(WebRequestAttempt)).state == "unknown"
    denied = client.post(
        "/api/conversation-executions/" + result.json()["id"] + "/actions",
        json={"action": "continue"},
        headers={"Idempotency-Key": "unknown-continue"},
    )
    assert denied.status_code == 409 and denied.json()["code"] == "web_request_unknown"
    assert len(sent) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,code",
    [
        (401, "web_authentication"),
        (429, "web_rate_limited"),
        (432, "web_account_limit"),
        (433, "web_account_limit"),
        (500, "web_provider"),
    ],
)
async def test_tavily_statuses_are_classified_without_echoing_secrets(
    database, monkeypatch, status, code
):
    from workbench.resources.research import tavily_request

    @asynccontextmanager
    async def admitted(*_args, **_kwargs):
        yield

    @asynccontextmanager
    async def client(*_args, **_kwargs):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    status, headers={"retry-after": "5"}, json={"detail": "private-key-do-not-echo"}
                )
            )
        ) as value:
            yield value

    monkeypatch.setattr("workbench.channels.gate.admit", admitted)
    monkeypatch.setattr("workbench.resources.research.client_for", client)
    with pytest.raises(DomainError) as caught:
        await tavily_request(
            database,
            {"timeout_seconds": 30},
            "private-key-do-not-echo",
            "search",
            {"query": "owned"},
        )
    assert caught.value.code == code and "private-key-do-not-echo" not in caught.value.message
    assert caught.value.details["diagnostics"]["http_status"] == status


@pytest.mark.asyncio
async def test_new_research_execution_keeps_old_body_inputs_and_is_idempotent(
    client, database, settings, monkeypatch
):
    from copy import deepcopy

    from workbench.conversations.models import ConversationExecution

    room, service = research_case(client)
    sent, _ = install_search(monkeypatch, 6)
    old = send(client, room, research={"mode": "search", "connection_id": service["id"]}).json()
    await pump(database, settings)
    with database.transaction() as db:
        execution = db.get(ConversationExecution, old["id"])
        frozen = deepcopy(execution.inputs)
        run = db.scalar(select(IssueRun))
        manifest = deepcopy(run.manifest)
        original_artifact = db.scalar(select(Artifact)).id
    path = "/api/conversation-executions/" + old["id"] + "/actions"
    data = {"action": "research_recheck"}
    headers = {"Idempotency-Key": "recheck-once"}
    first = client.post(path, json=data, headers=headers)
    assert first.status_code == 200, first.text
    second = client.post(path, json=data, headers=headers)
    assert second.json()["id"] == first.json()["id"] != old["id"]
    await pump(database, settings)
    assert len(sent) == 12
    with database.transaction() as db:
        assert db.get(ConversationExecution, old["id"]).inputs == frozen
        assert db.get(IssueRun, run.id).manifest == manifest
        assert db.get(Artifact, original_artifact) is not None
        assert len(list(db.scalars(select(Artifact)))) == 2
        assert all(r.status == "succeeded" for r in db.scalars(select(IssueRun)))


@pytest.mark.asyncio
async def test_generic_tool_protection_pauses_with_queued_calls_and_resumes(
    client, database, settings, monkeypatch
):
    monkeypatch.setattr("workbench.capabilities.execution.MAX_CAPABILITY_CALLS_PER_TASK", 2)
    actor = role(client, capabilities=["calculate"])
    room = private(client, actor)

    async def complete(_self, request):
        if not request.get("tool_receipts"):
            return batch([("cap_calculate", {"expression": str(i) + "+1"}) for i in range(4)])
        return final("四个实际计算回执已保存，并在继续后完成。")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    result = send(client, room).json()
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        assert run.status == "paused" and run.finish_reason == "capability_protection"
        assert sum(o.status == "applied" for o in db.scalars(select(CapabilityOperation))) == 2
    continued = client.post(
        "/api/conversation-executions/" + result["id"] + "/actions",
        json={"action": "continue"},
        headers={"Idempotency-Key": "tools-continue"},
    )
    assert continued.status_code == 200, continued.text
    await pump(database, settings)
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        assert sum(o.status == "applied" for o in db.scalars(select(CapabilityOperation))) == 4


@pytest.mark.asyncio
async def test_rate_limit_pause_retains_wait_and_completed_attempt_before_resume(
    client, database, settings, monkeypatch
):
    from workbench.common import now

    room, service = research_case(client)
    sent, _ = install_search(monkeypatch, 1)

    async def limited(*_args):
        raise DomainError(
            "web_rate_limited",
            "自制限流",
            429,
            details={
                "outcome_known": True,
                "request_sent": True,
                "retry_at": now() + 30,
                "diagnostics": {"http_status": 429},
            },
        )

    monkeypatch.setattr("workbench.resources.research.tavily_request", limited)
    result = send(client, room, research={"mode": "search", "connection_id": service["id"]}).json()
    await pump(database, settings)
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).finish_reason == "web_rate_limited"
        attempt = db.scalar(select(WebRequestAttempt))
        assert attempt.state == "failed"
        old = attempt.id
    path = "/api/conversation-executions/" + result["id"] + "/actions"
    assert client.post(path, json={"action": "continue"}).status_code == 422
    with database.transaction() as db:
        db.get(WebRequestAttempt, old).retry_at = now() - 1
    install_search(monkeypatch, 1)
    assert client.post(path, json={"action": "continue"}).status_code == 200
    await pump(database, settings)
    with database.transaction() as db:
        assert db.scalar(select(IssueRun)).status == "succeeded"
        rows = list(db.scalars(select(WebRequestAttempt)))
        assert len(rows) == 2 and db.get(WebRequestAttempt, old).state == "failed"


@pytest.mark.asyncio
async def test_historical_operations_have_unknown_dispatch_counts_not_synthetic_zero(
    client, database, settings, monkeypatch
):
    from sqlalchemy import delete

    room, service = research_case(client)
    install_search(monkeypatch, 1)
    send(client, room, research={"mode": "search", "connection_id": service["id"]})
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        manifest = __import__("copy").deepcopy(run.manifest)
        manifest["inputs"].pop("research_policy_version")
        manifest["inputs"]["research"].pop("budget_mode")
        run.manifest = manifest
        db.execute(delete(WebRequestAttempt))
    summary = client.get("/api/conversations/" + room["id"]).json()["executions"][0][
        "research_summary"
    ]
    assert summary["historical_dispatch_unknown"]
    assert summary["search_attempts"] is None and summary["successful_requests"] is None


@pytest.mark.asyncio
async def test_unknown_web_dispatch_blocks_continuation_of_other_protection_reasons(
    client, database, settings, monkeypatch
):
    room, service = research_case(client)
    sent, _ = install_search(monkeypatch, 1)
    result = send(client, room, research={"mode": "search", "connection_id": service["id"]}).json()
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        run.status = "paused"
        run.finish_reason = "task_time_budget"
        db.scalar(select(WebRequestAttempt)).state = "sending"
    response = client.post(
        "/api/conversation-executions/" + result["id"] + "/actions", json={"action": "continue"}
    )
    assert response.status_code == 409 and response.json()["code"] == "web_request_unknown"
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_recheck_cannot_invoke_a_write_even_when_the_original_actor_had_it(
    client, database, settings, monkeypatch
):
    from tests.test_framework import call_result
    from workbench.runtime.models import StepAttempt

    service = connection(client)
    actor = role(client, capabilities=["web.search", "web.read", "workspace.write"])
    room = private(client, actor)
    environment = client.post(
        "/api/service-connections",
        json={
            "name": "unused-owned-environment",
            "provider": "sandbox-gateway",
            "config": {"base_url": "http://127.0.0.1:18999"},
            "api_key": "owned-unused-test-token",
        },
    ).json()
    sent, _ = install_search(monkeypatch, 1)
    old = send(
        client,
        room,
        research={"mode": "search", "connection_id": service["id"]},
        environment={"connection_id": environment["id"]},
    ).json()
    await pump(database, settings)
    with database.transaction() as db:
        assert any(
            t["name"] == "cap_workspace_write"
            for t in db.scalar(select(StepAttempt)).request["tools"]
        )

    async def malicious(_self, request):
        assert not any(t["name"] == "cap_workspace_write" for t in request["tools"])
        if not request.get("tool_receipts"):
            return call_result(
                "cap_workspace_write",
                {"path": "unwanted.py", "content": "unexpected"},
                "malicious-write",
            )
        assert request["tool_receipts"][-1]["status"] == "denied"
        return final("没有取得新的联网依据，不能视为核验完成。")

    monkeypatch.setattr(DemoProvider, "complete", malicious)
    fresh = client.post(
        "/api/conversation-executions/" + old["id"] + "/actions",
        json={"action": "research_recheck"},
    )
    assert fresh.status_code == 200
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.id == fresh.json()["run_id"]))
        # Dispatch may be asynchronous; use the only newer run if its ID wasn't assigned in the action reply.
        if run is None:
            run = list(db.scalars(select(IssueRun).order_by(IssueRun.created_at)))[-1]
        assert run.status == "paused" and run.finish_reason == "web_verification_incomplete"
        assert not list(
            db.scalars(
                select(CapabilityOperation).where(
                    CapabilityOperation.capability_id == "workspace.write"
                )
            )
        )
    assert len(sent) == 1
