import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.test_project_workflows import create_flow, find_node, wait_until
from workbench.common import now
from workbench.main import create_app
from workbench.project_workflows.models import ProjectWorkflowRun
from workbench.qq_integration.dispatch import DispatchResult
from workbench.qq_integration.models import QQBot, QQReceipt, QQTarget
from workbench.qq_integration.service import QQConnector


class RecordingTransport:
    def __init__(self):
        self.apps = set()
        self.sent = []

    def status(self, app_id):
        return "connected" if app_id in self.apps else "offline"

    async def start(self, app_id, secret):
        self.apps.add(app_id)

    async def stop(self, app_id):
        self.apps.discard(app_id)

    async def close(self):
        self.apps.clear()

    async def send_text(self, app_id, scope, chat_id, content, *, message_id):
        self.sent.append((app_id, scope, chat_id, content, message_id))


@pytest.fixture
def client(database, settings):
    app = create_app(settings, database, seed=True)
    app.state.qq.transport = RecordingTransport()
    with TestClient(app) as client:
        yield client


def _ok(response):
    assert response.is_success, response.text
    if response.content:
        return response.json()


def _message(app_id, message_id, content, sender="operator", group="qq-group", role="owner"):
    return {
        "app_id": app_id,
        "kind": "message",
        "chat_scope": "group",
        "chat_id": group,
        "sender_id": sender,
        "member_role": role,
        "is_bot": False,
        "content": content,
        "message_id": message_id,
        "timestamp": int(now()),
    }


def _connector(client, database, settings):
    return QQConnector(database, settings, client.app.state.artifacts, RecordingTransport())


def _bot(client, app_id="100", mode="master", agent_version_id=None):
    data = _ok(
        client.post(
            "/api/qq/bots",
            json={
                "app_id": app_id,
                "label": "测试机器人",
                "mode": mode,
                "enabled": True,
                "client_secret": "fixture-secret",
                "agent_version_id": agent_version_id,
            },
        )
    )
    assert data["has_secret"] and "client_secret" not in data and "encrypted_secret" not in data


def _destination(client, **settings):
    data = _ok(
        client.post(
            "/api/qq/destinations",
            json={
                "label": "测试群",
                "chat_scope": "group",
                **settings,
            },
        )
    )
    return f"/api/qq/destinations/{data['id']}"


def _bind(client, connector, url, app_id="100", **options):
    pairing = _ok(client.post(f"{url}/pair", json={"app_id": app_id, **options}))
    connector.process_event(_message(app_id, f"bind-{pairing['code']}", f"/绑定 {pairing['code']}"))
    view = _ok(client.get("/api/qq/settings"))
    destination = next(item for item in view["destinations"] if url.endswith(item["id"]))
    captured = next(item for item in destination["targets"] if item["app_id"] == app_id)
    assert captured["status"] == "pending" and captured["pending_proof"]
    _ok(client.post(f"{url}/confirm", json={"pending_id": captured["pending_id"]}))


def test_pairing_permissions_removal_and_duplicate_events(client, database, settings, monkeypatch):
    connector = _connector(client, database, settings)
    _bot(client)
    destination = _destination(client)
    pair = _ok(client.post(f"{destination}/pair", json={"app_id": "100"}))
    command = f"/绑定 {pair['code']}"
    connector.process_event(_message("100", "untrusted", command, role="member"))
    assert not client.get("/api/qq/settings").json()["destinations"][0]["targets"]
    connector.process_event(_message("100", "trusted", command))
    assert (
        client.get("/api/qq/settings").json()["destinations"][0]["targets"][0]["status"]
        == "pending"
    )
    seen = []

    def dispatch(db, **data):
        seen.append(data)
        return DispatchResult("确认")

    monkeypatch.setattr("workbench.qq_integration.service.execute_command", dispatch)
    connector.process_event(_message("100", "before-confirm", "/帮助"))
    assert seen == []
    _bind(client, connector, destination, allow_publish=True)
    event = _message("100", "message", "/帮助")
    connector.process_event(event)
    connector.process_event(event)
    connector.process_event(_message("100", "intruder", "/帮助", sender="visitor"))
    connector.process_event(_message("100", "another-group", "/帮助", group="other"))
    connector.process_event({**event, "message_id": "bot", "is_bot": True})
    assert len(seen) == 1
    with database.transaction() as db:
        assert db.get(QQBot, "100").encrypted_secret != "fixture-secret"
        assert (
            db.scalar(
                select(func.count())
                .select_from(QQReceipt)
                .where(
                    QQReceipt.message_id == "message",
                )
            )
            == 1
        )
    connector.process_event({**event, "kind": "group_remove"})
    connector.process_event({**event, "message_id": "after-removal"})
    assert len(seen) == 1
    with database.transaction() as db:
        assert not db.scalar(select(QQTarget)).active


async def test_receipts_use_the_receiving_app_anchor_and_never_resend(
    client, database, settings, monkeypatch
):
    connector = _connector(client, database, settings)
    monkeypatch.setattr("workbench.qq_integration.service.find_spec", lambda _: True)
    _bot(client)
    expert = _ok(client.get("/api/agents"))[0]["version_id"]
    _bot(client, "200", "agent", expert)
    destination = _destination(client)
    _bind(client, connector, destination, "100")
    _bind(client, connector, destination, "200")
    event = _message("200", "expert-message", "/帮助")
    connector.process_event(event)
    connector.process_event(event)
    await connector.tick()
    await connector.tick()
    sends = [value for value in connector.transport.sent if value[-1] == "expert-message"]
    assert len(sends) == 1 and sends[0][:3] == ("200", "group", "qq-group")


def test_qq_workflow_alias_must_belong_to_destination_project(client):
    first = _ok(client.post("/api/projects", json={"title": "一"}))
    second = _ok(client.post("/api/projects", json={"title": "二"}))
    workflow = _ok(
        client.post(
            f"/api/projects/{first['id']}/workflows",
            json={"title": "评审", "mode": "empty"},
            headers={"Idempotency-Key": "qq-create-flow"},
        )
    )
    body = {
        "label": "测试群",
        "chat_scope": "group",
        "project_id": second["id"],
        "workflow_aliases": {
            "评审": {"workflow_id": workflow["id"], "revision": workflow["draft_revision"]}
        },
    }
    assert client.post("/api/qq/destinations", json=body).status_code == 404
    body["project_id"] = first["id"]
    assert client.post("/api/qq/destinations", json=body).is_success


async def test_qq_connects_real_workflow_to_an_independent_expert_publication(
    client, database, settings, monkeypatch
):
    connector = _connector(client, database, settings)
    monkeypatch.setattr("workbench.qq_integration.service.find_spec", lambda _: True)
    flow, _ = create_flow(client)
    _bot(client)
    destination = _destination(
        client,
        project_id=flow["project_id"],
        allow_start=True,
        workflow_aliases={"评审": {"workflow_id": flow["id"], "revision": flow["draft_revision"]}},
    )
    _bind(client, connector, destination)
    inbound = _message("100", "start", "/运行 评审")
    connector.process_event(inbound)
    connector.process_event(inbound)
    with database.transaction() as db:
        run = db.scalar(select(ProjectWorkflowRun))
        assert run and db.scalar(select(func.count()).select_from(ProjectWorkflowRun)) == 1
        run_id = run.id
    result = await wait_until(
        client,
        database,
        settings,
        run_id,
        lambda run: find_node(run, "draft")["status"] == "succeeded",
    )
    agent_version_id = find_node(result, "draft")["agent_version_id"]
    _bot(client, "200", "agent", agent_version_id)
    pair = _ok(client.post(f"{destination}/pair", json={"app_id": "200", "allow_publish": True}))
    connector.process_event(
        _message("200", "expert-bind", f"/绑定 {pair['code']}", group="expert-openid")
    )
    view = _ok(client.get("/api/qq/settings"))["destinations"][0]
    pending = next(target for target in view["targets"] if target["app_id"] == "200")
    _ok(client.post(f"{destination}/confirm", json={"pending_id": pending["pending_id"]}))
    request = {"app_id": "200", "run_id": run_id, "node_key": "draft", "text": "可以公开的摘要"}
    first = _ok(client.post(f"{destination}/publications", json=request))
    second = _ok(client.post(f"{destination}/publications", json=request))
    assert first["id"] == second["id"]
    await connector.tick()
    assert _ok(client.get(f"{destination}/publications"))["items"][0]["status"] == "sent"
    assert [value[:3] for value in connector.transport.sent if value[-1] is None] == [
        ("200", "group", "expert-openid"),
    ]
    connector.process_event(
        _message("200", "view-step", f"/查看 {run_id} draft", group="expert-openid")
    )
    await connector.tick()
    assert any(
        "可以公开的摘要" in value[3] and value[-1] == "view-step"
        for value in connector.transport.sent
    )
