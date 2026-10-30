import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.models import CapabilityOperation
from workbench.errors import DomainError
from workbench.runtime.providers import DemoProvider


@pytest.mark.asyncio
async def test_ambiguous_command_requires_real_receipt_and_retry_does_not_repeat_command(
    client, database, settings, monkeypatch
):
    service = client.post(
        "/api/service-connections",
        json={
            "name": "execution fixture",
            "provider": "sandbox-gateway",
            "config": {"base_url": "http://127.0.0.1:8091"},
            "api_key": "fixture-key",
        },
    ).json()
    agent = role(client, capabilities=["workspace.run"])
    grant(client, agent, ["workspace.run"])
    item = private(client, agent)
    commands = []

    async def gateway(config, key, method, path, *, body=None, params=None):
        if path == "/health":
            return {"protocol": "workbench-sandbox/1", "isolation_ready": True}
        if path == "/sessions":
            return {"session_id": body["session_id"]}
        if method == "POST" and path.endswith("/commands"):
            commands.append(body["operation_id"])
            raise DomainError("gateway_connection", "连接中断，远端结果未知", 502)
        if method == "GET" and "/commands/" in path:
            return {
                "status": "failed",
                "exit_code": 1,
                "stdout": "1 failed",
                "workspace_hash": "immutable-version",
            }
        raise AssertionError(path)

    monkeypatch.setattr("workbench.resources.gateway.gateway_request", gateway)

    async def complete(_self, request):
        if request["messages"][-1].get("role") == "tool":
            assert request["tool_receipts"][-1]["result"]["exit_code"] == 1
            return final("已核对远端退出码1，测试失败，不能宣称验证通过。")
        return call_result("cap_workspace_run", {"argv": ["python", "-m", "pytest"]})

    monkeypatch.setattr(DemoProvider, "complete", complete)
    sent = send(client, item, environment={"connection_id": service["id"]})
    assert sent.status_code == 202, sent.text
    await pump(database, settings)
    with database.transaction() as db:
        operation = db.scalar(select(CapabilityOperation))
        assert operation.status == "unknown"
        identity = operation.id
    observed = client.post("/api/capability-operations/" + identity + "/reconcile", json={})
    assert observed.status_code == 200, observed.text
    assert (
        observed.json()["status"] == "failed" and observed.json()["operation_status"] == "applied"
    )
    retry = client.post(
        "/api/conversation-executions/" + sent.json()["id"] + "/actions",
        json={"action": "retry"},
        headers={"Idempotency-Key": "retry-known"},
    )
    assert retry.status_code == 200, retry.text
    await pump(database, settings)
    assert len(commands) == 1
