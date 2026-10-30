"""Bound request bodies before multipart parsing, including chunked uploads."""

import re

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from workbench.policies import MAX_REQUEST_BYTES
from workbench.skills.packages import MAX_UPLOAD_BYTES

ATTACHMENT_BODY_BYTES = 51 * 1024 * 1024
ATTACHMENT_UPLOAD = re.compile(r"^/api/conversations/[^/]+/attachments$")


class UploadBodyLimit(MultiPartException):
    """Multipart parser closes its spooled files before returning the final 413."""


class RequestBodyLimit:
    def __init__(self, app: ASGIApp, limit: int | None = None, stream_paths=(), stream_limit=None):
        self.app = app
        self.limit = limit
        self.stream_paths = stream_paths
        self.stream_limit = stream_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        if ATTACHMENT_UPLOAD.fullmatch(scope["path"]):
            return await self.stream_upload(scope, receive, send)
        if any(pattern.fullmatch(scope["path"]) for pattern in self.stream_paths):
            return await self.stream_upload(scope, receive, send, self.stream_limit)
        limit = self.limit or (
            MAX_UPLOAD_BYTES + 1024 * 1024
            if scope["path"] == "/api/skills/import/upload"
            else MAX_REQUEST_BYTES
            if scope["path"].endswith("/memory") or scope["path"].endswith("/entries/adopt")
            else 1000000
        )
        chunks = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            data = message.get("body", b"")
            size += len(data)
            if size > limit:
                return await JSONResponse(
                    {"code": "body_limit", "message": "请求过大"}, status_code=413
                )(scope, receive, send)
            chunks.append(data)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)

    async def stream_upload(self, scope, receive, send, limit=None):
        limit = limit or self.limit or ATTACHMENT_BODY_BYTES
        headers = dict(scope.get("headers", []))
        length = headers.get(b"content-length")
        if length is not None:
            try:
                too_large = int(length) < 0 or int(length) > limit
            except ValueError:
                too_large = True
            if too_large:
                return await JSONResponse(
                    {"code": "body_limit", "message": "请求过大或长度无效"}, status_code=413
                )(scope, receive, send)
        size, overflow, started = 0, False, False

        async def counted_receive():
            nonlocal size, overflow
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    overflow = True
                    raise UploadBodyLimit("Attachment upload exceeds the bounded body limit")
            return message

        async def guarded_send(message):
            nonlocal started
            if overflow:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except Exception:
            if not overflow:
                raise
        if overflow and not started:
            await JSONResponse({"code": "body_limit", "message": "请求过大"}, status_code=413)(
                scope, receive, send
            )
