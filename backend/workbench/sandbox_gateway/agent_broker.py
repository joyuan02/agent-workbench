"""Independent encrypted agent key; executions receive expiring proxy tokens only."""

import json
import os
import secrets
import time
from pathlib import Path

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi.responses import StreamingResponse

from workbench.errors import DomainError


class AgentBroker:
    def __init__(self, root, port):
        self.root = Path(root)
        self.port = port
        self.tokens = {}
        self.operations = {}
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(180, connect=20), follow_redirects=False, trust_env=False
        )

    def load(self):
        encrypted = self.root / "agent-credential.enc"
        keyfile = self.root / "agent-credential.key"
        if not encrypted.exists():
            return {"revision": "initial", "model": "", "api_key": ""}
        try:
            return json.loads(Fernet(keyfile.read_bytes()).decrypt(encrypted.read_bytes()))
        except (OSError, ValueError, InvalidToken):
            raise DomainError(
                "agent_credential_invalid", "独立编码密钥文件无法校验，请在本机重新配置"
            ) from None

    def status(self):
        value = self.load()
        return {
            "configured": bool(value.get("api_key")),
            "model": value.get("model", ""),
            "revision": value["revision"],
            "authentication_tested": False,
            "credential_storage": "encrypted_in_execution_service",
            "credential_delivery": "expiring_broker_token_only",
        }

    def save(self, key, model, revision):
        previous = self.load()
        if revision != previous["revision"]:
            raise DomainError("agent_revision", "编码配置已变化，请刷新后重新保存", 409)
        if key is None:
            key = previous.get("api_key", "")
        if not isinstance(key, str) or not 10 <= len(key) <= 4096:
            raise DomainError("agent_key_required", "请填写用于独立编码环境的 OpenAI API Key")
        keyfile = self.root / "agent-credential.key"
        if not keyfile.exists():
            with os.fdopen(
                os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as stream:
                stream.write(Fernet.generate_key())
        value = {"api_key": key, "model": model, "revision": secrets.token_hex(16)}
        target = self.root / "agent-credential.enc"
        temporary = self.root / "agent-credential.pending"
        with os.fdopen(
            os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb"
        ) as stream:
            stream.write(Fernet(keyfile.read_bytes()).encrypt(json.dumps(value).encode()))
        os.replace(temporary, target)
        return self.status()

    def issue(self, operation_id, timeout):
        if not self.status()["configured"]:
            raise DomainError(
                "agent_key_required",
                "完整编码 Agent 尚未配置 OpenAI API Key，请在执行环境的“配置完整编码 Agent”中填写",
                409,
            )
        token = secrets.token_urlsafe(32)
        self.tokens[token] = {
            "operation_id": operation_id,
            "expires": time.monotonic() + min(600, timeout) + 20,
            "requests": 0,
            "responses": set(),
            "active": 0,
        }
        self.operations[operation_id] = token
        base = f"http://127.0.0.1:{self.port}/agent-proxy/{token}/v1"
        provider = {
            "name": "Workbench OpenAI broker",
            "base_url": base,
            "env_key": "CODEX_API_KEY",
            "wire_api": "responses",
            "supports_websockets": False,
        }
        arguments = [
            "-c",
            'model_provider="workbench"',
            "-c",
            "model_providers.workbench=" + json.dumps(provider).replace(": ", " = "),
        ]
        # JSON object keys must be bare TOML keys for the inline provider table.
        arguments[-1] = (
            "model_providers.workbench={"
            + ",".join(k + "=" + json.dumps(v) for k, v in provider.items())
            + "}"
        )
        return {
            "environment": {"CODEX_API_KEY": token},
            "arguments": arguments,
            "model": self.status()["model"],
        }

    def revoke(self, operation_id):
        token = self.operations.pop(operation_id, None)
        record = self.tokens.pop(token, None)
        return {"broker_model_requests": record["requests"]} if record else {}

    async def forward(self, token, endpoint, request):
        record = self.tokens.get(token)
        if not record or record["expires"] < time.monotonic():
            raise DomainError("agent_proxy_expired", "编码请求令牌已过期或不属于活动执行", 403)
        if request.headers.get("authorization") != "Bearer " + token:
            raise DomainError("agent_proxy_auth", "编码请求需要本执行的临时令牌", 401)
        if endpoint not in {"responses", "responses/compact", "models"} or (
            endpoint == "models"
        ) != (request.method == "GET"):
            raise DomainError("agent_proxy_scope", "编码代理仅提供当前执行所需的模型接口", 403)
        if record["requests"] >= 64 or record["active"] >= 2:
            raise DomainError("agent_proxy_budget", "本段编码请求达到保护边界，请查看执行记录", 429)
        body = await request.body()
        if len(body) > 4 * 1024 * 1024:
            raise DomainError("agent_proxy_size", "编码模型输入超过4MiB限制", 413)
        if body:
            try:
                payload = json.loads(body)
            except ValueError:
                raise DomainError("agent_proxy_body", "编码模型输入格式无效") from None
            if not isinstance(payload, dict):
                raise DomainError("agent_proxy_body", "编码模型输入必须为对象")
            if (
                payload.get("previous_response_id")
                and payload["previous_response_id"] not in record["responses"]
            ):
                raise DomainError("agent_proxy_response_scope", "不能续接其他执行的模型响应", 403)
        record["requests"] += 1
        record["active"] += 1
        try:
            response = await self.client.send(
                self.client.build_request(
                    request.method,
                    "https://api.openai.com/v1/" + endpoint,
                    content=body or None,
                    headers={
                        "Authorization": "Bearer " + self.load()["api_key"],
                        "Content-Type": "application/json",
                        "Accept": request.headers.get("accept", "text/event-stream"),
                    },
                ),
                stream=True,
            )
        except httpx.HTTPError:
            record["active"] -= 1
            raise DomainError(
                "agent_proxy_connection", "编码模型连接失败，请核对独立 API Key、账号和网络", 502
            ) from None
        if response.status_code >= 400:
            await response.aclose()
            record["active"] -= 1
            from fastapi.responses import JSONResponse

            return JSONResponse(
                {
                    "error": {
                        "code": "agent_model_http",
                        "message": f"OpenAI API 返回 HTTP {response.status_code}，请核对独立密钥、模型权限或账号额度。",
                    }
                },
                status_code=response.status_code,
            )

        async def content():
            size = 0
            pending = b""
            try:
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 24 * 1024 * 1024:
                        raise DomainError("agent_proxy_size", "编码模型响应超过资源限制", 502)
                    pending += chunk
                    if len(pending) > 2 * 1024 * 1024:
                        pending = b""
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        if line.startswith(b"data:"):
                            try:
                                event = json.loads(line[5:])
                                identity = (event.get("response") or {}).get("id")
                                if isinstance(identity, str):
                                    record["responses"].add(identity)
                            except (ValueError, AttributeError):
                                pass
                    yield chunk
            finally:
                record["active"] -= 1
                await response.aclose()

        return StreamingResponse(
            content(),
            status_code=response.status_code,
            media_type=response.headers.get("content-type", "application/json"),
        )

    async def close(self):
        self.tokens.clear()
        self.operations.clear()
        await self.client.aclose()
