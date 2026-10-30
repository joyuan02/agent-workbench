"""Run separately: python -m workbench.sandbox_gateway.main (Linux/WSL)."""

import asyncio
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from workbench.common import StrictModel
from workbench.errors import DomainError
from workbench.sandbox_gateway.engine import SandboxEngine


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WORKBENCH_SANDBOX_", extra="ignore")
    token: SecretStr
    backend: Literal["bubblewrap", "docker"] = "bubblewrap"
    docker_image: str = ""
    docker_cli: str | None = None
    readonly_inputs: bool = False
    managed_agent: bool = False
    agent_executable: str = "/opt/codex/bin/codex"
    root: Path = Path(tempfile.gettempdir()) / (
        "workbench-sandboxes-" + str(os.getuid() if hasattr(os, "getuid") else "user")
    )
    profiles: dict = Field(default_factory=dict)
    runtime_roots: list[str] = Field(default_factory=list)
    cgroup_root: Path | None = None
    memory_mb: int = Field(default=2048, ge=128, le=8192)
    pids: int = Field(default=128, ge=16, le=512)
    max_parallel: int = Field(default=2, ge=1, le=8)
    ttl_seconds: int = Field(default=7200, ge=600, le=86400)
    host: str = "127.0.0.1"
    port: int = Field(default=8091, ge=1, le=65535)

    @field_validator("profiles")
    @classmethod
    def validate_profiles(cls, profiles):
        import re

        for name, profile in profiles.items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name) or not isinstance(profile, dict):
                raise ValueError("执行器名称或配置无效")
            if set(profile) - {"kind", "executable", "allow_network", "env"} or profile.get(
                "kind", "codex-cli"
            ) not in ("codex-cli", "command"):
                raise ValueError("执行器配置包含不支持的字段或类型")
            if not isinstance(profile.get("env", {}), dict) or any(
                not isinstance(k, str) or not isinstance(v, str)
                for k, v in profile.get("env", {}).items()
            ):
                raise ValueError("环境变量必须为文本映射")
            if type(profile.get("allow_network", False)) is not bool:
                raise ValueError("allow_network 必须为布尔值")
        return profiles


class SessionCreate(StrictModel):
    session_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class FileWrite(StrictModel):
    path: str = Field(min_length=1, max_length=500)
    content: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(
        max_length=2 * 1024 * 1024
    )
    encoding: Literal["utf-8", "base64"] = "utf-8"
    expected_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Command(StrictModel):
    operation_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    argv: list[Annotated[str, StringConstraints(strip_whitespace=False)]] = Field(
        default_factory=list, max_length=100
    )
    stdin: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(
        default="", max_length=2 * 1024 * 1024
    )
    timeout: int = Field(default=60, ge=1, le=600)
    agent_profile: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=150, pattern=r"^[a-zA-Z0-9_./:-]*$")


class ImportFiles(StrictModel):
    files: list[dict] = Field(min_length=1, max_length=100)


def create_gateway(config=None):
    config = config or GatewaySettings()
    if len(config.token.get_secret_value()) < 24:
        raise RuntimeError("WORKBENCH_SANDBOX_TOKEN 至少24字符")
    engine = SandboxEngine(
        config.root,
        config.profiles,
        config.runtime_roots,
        config.cgroup_root,
        config.memory_mb,
        config.pids,
    )
    if config.backend == "docker":
        if config.runtime_roots:
            raise RuntimeError("Docker 后端只使用固定镜像，不接受宿主运行时目录")
        from workbench.sandbox_gateway.docker_engine import DockerSandboxEngine

        engine = DockerSandboxEngine(
            config.root,
            config.docker_image,
            config.docker_cli,
            config.profiles,
            config.memory_mb,
            config.pids,
        )
    if config.readonly_inputs:
        engine.protected_inputs = True
    if config.managed_agent:
        from workbench.sandbox_gateway.agent_broker import AgentBroker

        if "codex" in engine.profiles:
            raise RuntimeError("受管编码 Agent 使用独立密钥配置，不复用手写 codex profile")
        engine.profiles = {
            **engine.profiles,
            "codex": {
                "kind": "codex-cli",
                "executable": config.agent_executable,
                "allow_network": True,
                "env": {},
            },
        }
        engine.agent_broker = AgentBroker(config.root, config.port)
        from workbench.common import fingerprint

        engine.base_profile_hash = fingerprint(
            {
                "engine": engine.profile_hash,
                "profiles": engine.profiles,
                "runtime_roots": engine.runtime_roots,
                "readonly_inputs": config.readonly_inputs,
                "executable": config.agent_executable,
            }
        )
        engine.profile_hash = fingerprint(
            {
                "base": engine.base_profile_hash,
                "agent_revision": engine.agent_broker.status()["revision"],
            }
        )
    os.chmod(engine.root, 0o700)
    semaphore = asyncio.Semaphore(config.max_parallel)

    async def cleanup():
        while True:
            await asyncio.sleep(60)
            for path in engine.root.iterdir():
                if (
                    path.is_dir()
                    and len(path.name) == 64
                    and not engine.lock(path.name).locked()
                    and path.stat().st_mtime < time.time() - config.ttl_seconds
                ):
                    shutil.rmtree(path)

    @asynccontextmanager
    async def lifespan(_app):
        # One owner per root; receipts and file commits must not race other servers.
        import sys

        if sys.platform != "linux" and config.backend != "docker":
            raise RuntimeError("隔离执行服务需要 Linux 或 WSL2；平台网页和API可继续运行在Windows")
        owner = (engine.root / "service.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                owner.seek(0)
                owner.write(b"0")
                owner.flush()
                owner.seek(0)
                msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            owner.close()
            raise RuntimeError("该执行目录已有服务实例，请使用独立目录") from None
        engine.recover()
        await engine.probe()
        if config.managed_agent and engine.ready:
            from workbench.common import fingerprint

            identity = fingerprint({"probe": "codex_inner_boundary", "at": time.time()})
            await engine.create(identity)
            result = await engine.command(
                identity,
                "codex-inner-probe",
                [
                    config.agent_executable,
                    "sandbox",
                    "--",
                    "/usr/bin/python3",
                    "-c",
                    "print('MAC_CODEX_INNER_BOUNDARY_OK')",
                ],
                timeout=20,
            )
            engine.agent_runtime_ready = result.get(
                "status"
            ) == "succeeded" and "MAC_CODEX_INNER_BOUNDARY_OK" in result.get("stdout", "")
        housekeeping = asyncio.create_task(cleanup())
        try:
            yield
        finally:
            housekeeping.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await housekeeping
            for operation_id in list(engine.processes):
                await engine.cancel(operation_id)
            if getattr(engine, "agent_broker", None):
                await engine.agent_broker.close()
            owner.close()

    app = FastAPI(title="Workbench isolated execution service", lifespan=lifespan)
    app.state.engine = engine

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        if request.url.path.startswith("/agent-proxy/") and getattr(engine, "agent_broker", None):
            return await call_next(request)
        if not secrets.compare_digest(
            request.headers.get("authorization", ""), "Bearer " + config.token.get_secret_value()
        ):
            return JSONResponse({"code": "unauthorized", "message": "执行服务需要访问凭据"}, 401)
        return await call_next(request)

    from workbench.request_limits import RequestBodyLimit

    app.add_middleware(
        RequestBodyLimit,
        limit=4 * 1024 * 1024,
        stream_paths=(re.compile(r"^/sessions/[a-f0-9]{64}/inputs$"),),
        stream_limit=50 * 1024 * 1024,
    )

    @app.exception_handler(DomainError)
    async def error(_request, exc):
        return JSONResponse({"code": exc.code, "message": exc.message}, exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return JSONResponse(
            {"code": "invalid_arguments", "message": "执行参数格式、路径或大小不符合要求"}, 422
        )

    @app.get("/health")
    async def health():
        return engine.health()

    @app.get("/agent-configuration")
    async def agent_configuration():
        if not getattr(engine, "agent_broker", None):
            raise DomainError("agent_setup_unavailable", "此执行服务尚未提供受管编码配置", 404)
        return {
            **engine.agent_broker.status(),
            "runtime_ready": getattr(engine, "agent_runtime_ready", False),
            "profile": "codex",
        }

    from workbench.resources.schemas import AgentSetup

    @app.post("/agent-configuration")
    async def configure_agent(data: AgentSetup):
        if not getattr(engine, "agent_broker", None):
            raise DomainError("agent_setup_unavailable", "此执行服务尚未提供受管编码配置", 404)
        if engine.processes or engine.agent_broker.operations:
            raise DomainError(
                "agent_setup_running", "执行服务仍有活动操作，请完成或停止后再修改编码配置", 409
            )
        result = engine.agent_broker.save(
            data.api_key.get_secret_value() if data.api_key is not None else None,
            data.model,
            data.expected_revision,
        )
        from workbench.common import fingerprint

        engine.profile_hash = fingerprint(
            {"base": engine.base_profile_hash, "agent_revision": result["revision"]}
        )
        return {
            **result,
            "runtime_ready": getattr(engine, "agent_runtime_ready", False),
            "profile": "codex",
            "message": "配置已加密保存，未调用模型。新执行使用该配置；已有执行不热换编码环境。",
        }

    @app.api_route("/agent-proxy/{token}/v1/{endpoint:path}", methods=["POST", "GET"])
    async def agent_proxy(token: str, endpoint: str, request: Request):
        if not getattr(engine, "agent_broker", None):
            raise DomainError("agent_proxy_unavailable", "编码代理不可用", 404)
        return await engine.agent_broker.forward(token, endpoint, request)

    @app.post("/control/stop")
    async def stop_operations():
        engine.ready = False
        results = [await engine.cancel(operation_id) for operation_id in list(engine.processes)]
        return {"accepting_new_commands": False, "stops": results}

    @app.post("/sessions/{identity}/inputs")
    async def stream_input(identity: str, request: Request, path: str, sha256: str):
        from workbench.sandbox_gateway.engine import digest, safe_path

        if not engine.ready or not getattr(engine, "protected_inputs", False):
            raise DomainError("sandbox_stream_unavailable", "当前环境未开放受限二进制输入", 409)
        if not path.startswith("inputs/") or not re.fullmatch(r"[a-f0-9]{64}", sha256):
            raise DomainError(
                "sandbox_input_scope", "二进制输入必须位于专用 inputs 目录并提供 SHA256"
            )
        async with engine.lock(identity):
            root = engine.session(identity) / "files"
            target = safe_path(root, path)
            temporary = engine.session(identity) / (
                "upload-" + __import__("uuid").uuid4().hex + ".pending"
            )
            count = 0
            checksum = hashlib.sha256()
            try:
                with temporary.open("xb") as stream:
                    async for chunk in request.stream():
                        count += len(chunk)
                        if count > 50 * 1024 * 1024:
                            raise DomainError("sandbox_input_limit", "单个原件超过50MiB", 413)
                        checksum.update(chunk)
                        stream.write(chunk)
                if checksum.hexdigest() != sha256:
                    raise DomainError("sandbox_input_integrity", "输入字节与冻结哈希不匹配", 409)
                if target.exists():
                    if digest(target.read_bytes()) != sha256:
                        raise DomainError(
                            "sandbox_input_conflict", "固定输入已存在且内容不同，拒绝覆盖", 409
                        )
                    return {
                        "path": path,
                        "hash": sha256,
                        "bytes": count,
                        "reused": True,
                        "readonly": True,
                    }
                total = (
                    sum(
                        p.stat().st_size
                        for p in (root / "inputs").rglob("*")
                        if p.is_file() and not p.is_symlink()
                    )
                    if (root / "inputs").exists()
                    else 0
                )
                if total + count > 100 * 1024 * 1024:
                    raise DomainError("sandbox_input_limit", "工程输入总量超过100MiB", 413)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(temporary, target)
                return {"path": path, "hash": sha256, "bytes": count, "readonly": True}
            finally:
                temporary.unlink(missing_ok=True)

    @app.post("/sessions")
    async def create(data: SessionCreate):
        return await engine.create(data.session_id)

    @app.get("/sessions/{identity}/files")
    async def read_file(identity: str, path: str | None = None):
        engine.session(identity).touch()
        return await engine.files(identity, "read" if path else "list", path)

    @app.post("/sessions/{identity}/files")
    async def write_file(identity: str, data: FileWrite):
        engine.session(identity).touch()
        return await engine.files(
            identity, "write", data.path, data.content, data.expected_hash, data.encoding
        )

    @app.post("/sessions/{identity}/commands")
    async def run(identity: str, data: Command):
        engine.session(identity).touch()
        async with semaphore:
            return await engine.command(
                identity,
                data.operation_id,
                data.argv,
                data.stdin,
                data.timeout,
                data.agent_profile,
                data.model,
            )

    @app.post("/sessions/{identity}/imports")
    async def import_files(identity: str, data: ImportFiles):
        return await engine.import_files(identity, data.files)

    @app.get("/sessions/{identity}/commands/{operation_id}")
    async def receipt(identity: str, operation_id: str):
        if not operation_id.replace("-", "").replace("_", "").isalnum():
            raise DomainError("sandbox_operation", "操作标识无效")
        path = engine.session(identity) / "commands" / (operation_id + ".json")
        if not path.is_file():
            raise DomainError("sandbox_receipt", "操作回执不存在", 404)
        result = json.loads(path.read_text())
        if result["status"] == "running" and operation_id not in engine.processes:
            result["status"] = "unknown"
        return result

    @app.post("/sessions/{identity}/commands/{operation_id}/cancel")
    async def cancel(identity: str, operation_id: str):
        if engine.operation_sessions.get(operation_id, identity) != identity:
            raise DomainError("sandbox_operation_scope", "不能停止其他会话的执行", 403)
        path = engine.session(identity) / "commands" / (operation_id + ".json")
        if not operation_id.replace("-", "").replace("_", "").isalnum() or not path.is_file():
            raise DomainError("sandbox_receipt", "操作不属于本会话或回执不存在", 404)
        return await engine.cancel(operation_id)

    return app


def main():
    import uvicorn

    config = GatewaySettings()
    uvicorn.run(create_gateway(config), host=config.host, port=config.port, workers=1)


if __name__ == "__main__":
    main()
