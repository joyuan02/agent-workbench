import asyncio
from types import SimpleNamespace

import httpx
import pytest

from workbench.qq_integration import transport


def test_normalize_qq_events_keeps_app_and_native_identifiers():
    body = {
        "id": "message",
        "group_openid": "group",
        "author": {"member_openid": "member", "member_role": "admin", "bot": False},
        "content": " /bind code ",
        "timestamp": "2026-11-13T15:04:05+08:00",
        "message_scene": {"ext": ["auth_token=sensitive"]},
    }
    payload = {"op": 0, "t": "GROUP_AT_MESSAGE_CREATE", "id": "envelope", "d": body}
    assert transport.normalize_event("app", payload) == {
        "app_id": "app",
        "kind": "message",
        "chat_scope": "group",
        "chat_id": "group",
        "sender_id": "member",
        "member_role": "admin",
        "message_id": "message",
        "content": "/bind code",
        "is_bot": False,
        "event_id": "envelope",
        "timestamp": "2026-11-13T15:04:05+08:00",
    }
    assert transport.normalize_event("app", {**payload, "t": "GROUP_MESSAGE_CREATE"}) is None
    body["author"]["bot"] = True
    assert transport.normalize_event("app", payload) is None

    payload["t"] = "C2C_MESSAGE_CREATE"
    body["author"] = {"user_openid": "peer"}
    private_message = transport.normalize_event("app", payload)
    assert private_message is not None
    assert private_message["chat_id"] == private_message["sender_id"] == "peer"

    payload["d"] = {"group_openid": "group", "op_member_openid": "operator", "timestamp": 123}
    for name, kind in (("GROUP_ADD_ROBOT", "group_add"), ("GROUP_DEL_ROBOT", "group_remove")):
        event = transport.normalize_event("app", {**payload, "t": name})
        assert event is not None
        assert event["kind"] == kind
        assert event["chat_scope"] == "group"
        assert event["sender_id"] == "operator"
        assert event["timestamp"] == 123
        assert event["message_id"] is None
        assert event["event_id"] == "envelope"


async def test_qq_transport_uses_current_api_and_separates_reply_from_proactive(monkeypatch):
    calls = []
    ready = asyncio.Event()
    notified = asyncio.Event()
    events = []

    async def on_event(event):
        events.append(event)
        notified.set()

    def reply(request):
        import json

        body = json.loads(request.content) if request.content else None
        calls.append((request.method, str(request.url), request.headers.get("Authorization"), body))
        if request.url.path.endswith("getAppAccessToken"):
            return httpx.Response(200, json={"access_token": "token", "expires_in": "7200"})
        if request.url.path == "/gateway":
            return httpx.Response(200, json={"url": "wss://api.bot.qq.com/websocket/"})
        return httpx.Response(200, json={"id": "sent"})

    class Gateway:
        def __init__(self, callbacks, on_payload, log_tag):
            self.callbacks = callbacks
            self.on_payload = on_payload

        async def run(self, gateway_url):
            assert gateway_url == "wss://api.bot.qq.com/websocket/"
            self.callbacks.on_connected()
            self.on_payload(
                {
                    "op": 0,
                    "t": "GROUP_ADD_ROBOT",
                    "d": {"group_openid": "group"},
                }
            )
            ready.set()
            await asyncio.Event().wait()

        async def stop(self):
            pass

    monkeypatch.setattr(transport, "_load_gateway", lambda: (Gateway, SimpleNamespace))
    client = transport.QQTransport(on_event)
    client._http = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    try:
        await client.start("app", "secret")
        await asyncio.wait_for(ready.wait(), 1)
        await asyncio.wait_for(notified.wait(), 1)
        assert client.status("app") == "connected"
        assert events[0]["chat_id"] == "group"
        assert await client.send_text("app", "group", "group", "passive", message_id="message") == {
            "id": "sent",
        }
        await client.send_text("app", "c2c", "peer", "proactive")
    finally:
        await client.close()
    assert client.status("app") == "offline"
    assert calls == [
        (
            "POST",
            "https://api.bot.qq.com/app/getAppAccessToken",
            None,
            {"appId": "app", "clientSecret": "secret"},
        ),
        ("GET", "https://api.bot.qq.com/gateway", "QQBot token", None),
        (
            "POST",
            "https://api.bot.qq.com/v2/groups/group/messages",
            "QQBot token",
            {"content": "passive", "msg_type": 0, "msg_id": "message", "msg_seq": 1},
        ),
        (
            "POST",
            "https://api.bot.qq.com/v2/users/peer/messages",
            "QQBot token",
            {"content": "proactive", "msg_type": 0},
        ),
    ]


async def test_qq_api_preserves_error_code_and_trace_without_message_body():
    def reply(_):
        return httpx.Response(
            200,
            json={
                "code": 100016,
                "trace_id": "trace",
                "message": "do not display",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        api = transport._BotApi(client, "app", "secret")
        with pytest.raises(transport.QQTransportError) as captured:
            await api.token()
        assert captured.value.code == "100016"
        assert captured.value.status_code == 200
        assert captured.value.trace_id == "trace"
        assert "do not display" not in str(captured.value)


async def test_pinned_sdk_adapter_keeps_membership_dispatch_and_limits_intent():
    pytest.importorskip("qqbot_agent_sdk")
    gateway, callbacks = transport._load_gateway()
    seen = []
    sent = []

    async def send_json(payload):
        sent.append(payload)

    async def receive(_, __):
        pass

    socket = gateway(
        callbacks(
            on_message_event=receive,
            on_connected=lambda: None,
            on_disconnected=lambda: None,
            on_fatal_error=lambda *_: None,
            get_token=lambda: "token",
            get_session=lambda: (None, None),
            set_session=lambda *_: None,
            set_heartbeat_interval=lambda _: None,
            clear_token=lambda: None,
            fail_pending=lambda _: None,
            get_gateway_url=lambda: "wss://api.bot.qq.com/websocket/",
        ),
        seen.append,
        "MAC QQ test",
    )
    socket._ws = SimpleNamespace(closed=False, send_json=send_json)
    await socket._send_identify()
    assert sent[0]["d"]["intents"] == 1 << 25
    event = {
        "op": 0,
        "t": "GROUP_ADD_ROBOT",
        "id": "envelope",
        "s": 7,
        "d": {"group_openid": "group"},
    }
    socket._dispatch_payload(event)
    assert seen == [event]
