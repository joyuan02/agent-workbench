from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict
from urllib.parse import quote, urlsplit

import httpx

_API_ORIGIN = "https://api.bot.qq.com"
_GATEWAY_HOSTS = {"api.bot.qq.com", "api.sgroup.qq.com", "sandbox.api.sgroup.qq.com"}
_MESSAGE_EVENTS = {"C2C_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE"}
_MEMBERSHIP_EVENTS = {"GROUP_ADD_ROBOT": "group_add", "GROUP_DEL_ROBOT": "group_remove"}
_GROUP_AND_C2C_INTENT = 1 << 25
_REQUEST_TIMEOUT = 10.0
_START_RETRY_DELAYS = (2, 10, 30)
_START_RETRY_CODES = {"network_error", "100001"}
_START_RETRY_STATUSES = {429, 500, 502, 503, 504}
_logger = logging.getLogger(__name__)


class QQEvent(TypedDict):
    app_id: str
    kind: str
    chat_scope: Literal["c2c", "group"]
    chat_id: str
    sender_id: str
    member_role: str
    message_id: str | None
    content: str
    is_bot: bool
    event_id: str | None
    timestamp: str | int | None


QQEventHandler = Callable[[QQEvent], Awaitable[None] | None]


class QQTransportError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        status_code: int | None = None,
        trace_id: str | None = None,
    ) -> None:
        self.code = code
        self.status_code = status_code
        self.trace_id = trace_id
        super().__init__(f"QQ transport error: {code}")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def normalize_event(app_id: str, payload: Mapping[str, Any]) -> QQEvent | None:
    """Extract supported QQ Dispatch events without keeping credentials or attachments."""
    if payload.get("op") != 0:
        return None
    event_type = _text(payload.get("t"))
    body = payload.get("d")
    if not isinstance(body, dict):
        return None
    event_id = _text(payload.get("id")) or None
    timestamp = body.get("timestamp")
    if type(timestamp) not in (str, int):
        timestamp = None

    if event_type in _MEMBERSHIP_EVENTS:
        chat_id = _text(body.get("group_openid"))
        if not chat_id:
            return None
        return QQEvent(
            app_id=app_id,
            kind=_MEMBERSHIP_EVENTS[event_type],
            chat_scope="group",
            chat_id=chat_id,
            sender_id=_text(body.get("op_member_openid")),
            member_role="",
            message_id=None,
            content="",
            is_bot=False,
            event_id=event_id,
            timestamp=timestamp,
        )

    if event_type not in _MESSAGE_EVENTS:
        return None
    author = body.get("author")
    if not isinstance(author, dict):
        return None
    is_group = event_type == "GROUP_AT_MESSAGE_CREATE"
    sender_id = _text(author.get("member_openid" if is_group else "user_openid"))
    chat_id = _text(body.get("group_openid")) if is_group else sender_id
    message_id = _text(body.get("id"))
    content = _text(body.get("content"))
    is_bot = author.get("bot") is True
    if not (chat_id and sender_id and message_id and content) or (is_group and is_bot):
        return None
    return QQEvent(
        app_id=app_id,
        kind="message",
        chat_scope="group" if is_group else "c2c",
        chat_id=chat_id,
        sender_id=sender_id,
        member_role=_text(author.get("member_role")),
        message_id=message_id,
        content=content,
        is_bot=is_bot,
        event_id=event_id,
        timestamp=timestamp,
    )


class _BotApi:
    def __init__(self, http: httpx.AsyncClient, app_id: str, client_secret: str) -> None:
        self.http = http
        self.app_id = app_id
        self.client_secret = client_secret
        self._token: str | None = None
        self._refresh_at = 0.0
        self._token_lock = asyncio.Lock()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"QQBot {token}"} if token else None
        try:
            response = await self.http.request(
                method,
                f"{_API_ORIGIN}{path}",
                headers=headers,
                json=data,
                timeout=_REQUEST_TIMEOUT,
            )
        except httpx.RequestError:
            raise QQTransportError("network_error") from None
        trace_id = response.headers.get("X-Tps-trace-ID")
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise QQTransportError(
                "invalid_response",
                status_code=response.status_code,
                trace_id=trace_id,
            )
        code = body.get("err_code") or body.get("code")
        if not isinstance(code, (str, int)):
            code = None
        if not response.is_success or code not in (None, 0, "0"):
            raise QQTransportError(
                str(code) if code else f"http_{response.status_code}",
                status_code=response.status_code,
                trace_id=trace_id or _text(body.get("trace_id")) or None,
            )
        return body

    async def token(self) -> str:
        async with self._token_lock:
            if self._token and time.monotonic() < self._refresh_at:
                return self._token
            body = await self._request(
                "POST",
                "/app/getAppAccessToken",
                data={"appId": self.app_id, "clientSecret": self.client_secret},
            )
            token = _text(body.get("access_token"))
            try:
                lifetime = int(body.get("expires_in"))
            except (TypeError, ValueError):
                lifetime = 0
            if not token or lifetime <= 0:
                raise QQTransportError("invalid_token_response")
            self._token = token
            self._refresh_at = time.monotonic() + max(1, lifetime - min(60, lifetime // 2))
            return token

    def clear_token(self) -> None:
        self._token = None

    async def gateway_url(self) -> str:
        body = await self._request("GET", "/gateway", token=await self.token())
        url = _text(body.get("url"))
        try:
            parsed = urlsplit(url)
            valid = (
                parsed.scheme == "wss"
                and parsed.hostname in _GATEWAY_HOSTS
                and parsed.port in (None, 443)
                and parsed.username is None
                and parsed.password is None
            )
        except ValueError:
            valid = False
        if not valid:
            raise QQTransportError("invalid_gateway_url")
        return url

    async def send(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._request("POST", path, token=await self.token(), data=data)
        except QQTransportError as error:
            if error.status_code != 401:
                raise
        self.clear_token()
        return await self._request("POST", path, token=await self.token(), data=data)


def _load_gateway():
    # Optional dependency. Restrict the adaptation to the pinned SDK's gateway hooks.
    try:
        from qqbot_agent_sdk import QQWebSocket, WSCallbacks
    except ImportError:
        raise QQTransportError("sdk_unavailable") from None

    class WorkbenchQQWebSocket(QQWebSocket):
        def __init__(self, callbacks, on_payload, log_tag):
            super().__init__(callbacks, log_tag=log_tag)
            self._on_payload = on_payload

        def _dispatch_payload(self, raw):
            super()._dispatch_payload(raw)
            # The SDK's standard callback omits unknown dispatches and the envelope ID.
            self._on_payload(raw)

        async def _read_events(self):
            await super()._read_events()
            if self._running and not self._stop_requested:
                raise ConnectionError("QQ gateway closed")

        async def _send_ws_json(self, payload, label):
            if payload.get("op") == 2:
                payload["d"]["intents"] = _GROUP_AND_C2C_INTENT
            return await super()._send_ws_json(payload, label)

        async def run(self, gateway_url):
            # Use the SDK's asyncio lifecycle on the workbench loop.
            await self._run_ws_async(gateway_url)

    return WorkbenchQQWebSocket, WSCallbacks


@dataclass(slots=True)
class _Connection:
    api: _BotApi
    status: str = "connecting"
    error: QQTransportError | None = None
    session_id: str | None = None
    last_seq: int | None = None
    task: asyncio.Task[None] | None = None
    handlers: set[asyncio.Task[None]] = field(default_factory=set)


class QQTransport:
    def __init__(self, handler: QQEventHandler) -> None:
        self._handler = handler
        self._connections: dict[str, _Connection] = {}
        self._http: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    def status(self, app_id: str) -> str:
        connection = self._connections.get(app_id)
        return connection.status if connection else "offline"

    def last_error(self, app_id: str) -> QQTransportError | None:
        connection = self._connections.get(app_id)
        return connection.error if connection else None

    async def start(self, app_id: str, client_secret: str) -> None:
        """Start connecting in the background. READY is reflected by status()."""
        if not app_id.strip() or not client_secret.strip():
            raise QQTransportError("missing_credentials")
        async with self._lock:
            current = self._connections.get(app_id)
            if current and current.api.client_secret == client_secret and current.status != "error":
                return
            gateway, callbacks = _load_gateway()
            await self._stop_connection(app_id)
            if self._http is None:
                self._http = httpx.AsyncClient()
            connection = _Connection(_BotApi(self._http, app_id, client_secret))
            self._connections[app_id] = connection
            connection.task = asyncio.create_task(self._run(connection, gateway, callbacks))

    async def _run(self, connection: _Connection, gateway_type, callbacks_type) -> None:
        loop = asyncio.get_running_loop()

        async def receive(_: str, __: dict[str, Any]) -> None:
            pass  # All supported events use the envelope-aware payload hook.

        def connected() -> None:
            connection.status = "connected"
            connection.error = None

        def disconnected() -> None:
            connection.status = "disconnected"

        def failed(code: str, _: str) -> None:
            connection.status = "error"
            connection.error = QQTransportError(code)

        def store_session(session_id: str | None, seq: int | None) -> None:
            connection.session_id = session_id
            connection.last_seq = seq

        def get_token() -> str:
            # The SDK calls synchronous callbacks in a worker thread.
            future = asyncio.run_coroutine_threadsafe(connection.api.token(), loop)
            try:
                return future.result(_REQUEST_TIMEOUT + 5)
            except TimeoutError:
                future.cancel()
                raise

        def get_gateway_url() -> str:
            future = asyncio.run_coroutine_threadsafe(connection.api.gateway_url(), loop)
            try:
                return future.result(_REQUEST_TIMEOUT * 2 + 5)
            except TimeoutError:
                future.cancel()
                raise

        def on_payload(payload: Mapping[str, Any]) -> None:
            event = normalize_event(connection.api.app_id, payload)
            if event is not None:
                task = asyncio.create_task(self._dispatch(event))
                connection.handlers.add(task)
                task.add_done_callback(connection.handlers.discard)

        for attempt in range(len(_START_RETRY_DELAYS) + 1):
            socket = gateway_type(
                callbacks_type(
                    on_message_event=receive,
                    on_connected=connected,
                    on_disconnected=disconnected,
                    on_fatal_error=failed,
                    get_token=get_token,
                    get_session=lambda: (connection.session_id, connection.last_seq),
                    set_session=store_session,
                    set_heartbeat_interval=lambda _: None,
                    clear_token=lambda: loop.call_soon_threadsafe(connection.api.clear_token),
                    fail_pending=lambda _: None,
                    get_gateway_url=get_gateway_url,
                ),
                on_payload,
                "MAC QQ",
            )
            try:
                await socket.run(await connection.api.gateway_url())
                if connection.status == "error":
                    return
                connection.error = QQTransportError("gateway_connection_error")
            except QQTransportError as error:
                connection.error = error
                if (
                    error.code not in _START_RETRY_CODES
                    and error.status_code not in _START_RETRY_STATUSES
                ):
                    break
            except Exception:
                connection.error = QQTransportError("gateway_connection_error")
            finally:
                await socket.stop()
            if attempt < len(_START_RETRY_DELAYS):
                connection.status = "disconnected"
                await asyncio.sleep(_START_RETRY_DELAYS[attempt])
        connection.status = "error"

    async def _dispatch(self, event: QQEvent) -> None:
        try:
            result = self._handler(event)
            if inspect.isawaitable(result):
                await result
        except Exception as error:
            _logger.error("QQ event handler failed (%s)", type(error).__name__)

    async def _stop_connection(
        self,
        app_id: str,
        caller: asyncio.Task[Any] | None = None,
    ) -> None:
        connection = self._connections.pop(app_id, None)
        if connection is None:
            return
        tasks = [*connection.handlers]
        if connection.task is not None:
            tasks.append(connection.task)
        caller = caller or asyncio.current_task()
        tasks = [task for task in tasks if task is not caller]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self, app_id: str) -> None:
        async with self._lock:
            await self._stop_connection(app_id)

    async def close(self) -> None:
        async with self._lock:
            caller = asyncio.current_task()
            await asyncio.gather(
                *(self._stop_connection(app_id, caller) for app_id in tuple(self._connections))
            )
            if self._http is not None:
                await self._http.aclose()
                self._http = None

    async def send_text(
        self,
        app_id: str,
        chat_scope: str,
        chat_id: str,
        content: str,
        *,
        message_id: str | None = None,
        msg_seq: int = 1,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        """Send using this app's QQ identifiers. An unanchored send is proactive."""
        route = {"c2c": "users", "group": "groups"}.get(chat_scope)
        if route is None or not chat_id or not content.strip():
            raise QQTransportError("invalid_message")
        if (message_id and event_id) or not 1 <= msg_seq <= 65535:
            raise QQTransportError("invalid_reply_anchor")
        connection = self._connections.get(app_id)
        if connection is None:
            raise QQTransportError("connection_offline")
        data = {"msg_type": 0, "content": content}
        if message_id:
            data.update(msg_id=message_id, msg_seq=msg_seq)
        if event_id:
            data.update(event_id=event_id, msg_seq=msg_seq)
        return await connection.api.send(f"/v2/{route}/{quote(chat_id, safe='')}/messages", data)
