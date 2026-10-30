import base64
import hashlib
import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from workbench.errors import DomainError
from workbench.resources.agent_driver import parse_codex_output
from workbench.resources.files import read_file, save_file
from workbench.resources.test_reports import junit_report
from workbench.runtime.artifacts import ArtifactStore
from workbench.sandbox_gateway.engine import SandboxEngine, safe_path
from workbench.sandbox_gateway.main import GatewaySettings, create_gateway


def exported(name, data):
    return {
        "path": name,
        "content": base64.b64encode(data).decode(),
        "encoding": "base64",
        "hash": hashlib.sha256(data).hexdigest(),
    }


@pytest.mark.asyncio
async def test_gateway_fails_closed_when_isolation_unavailable_and_requires_auth(
    tmp_path, monkeypatch
):
    async def probe(self):
        self.ready = False
        return False

    monkeypatch.setattr(SandboxEngine, "probe", probe)
    config = GatewaySettings(token=SecretStr("a" * 30), root=tmp_path)
    # HTTP authorization/fail-closed contract does not start the Linux service.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_gateway(config)), base_url="http://testserver"
    ) as client:
        assert (await client.get("/health")).status_code == 401
        client.headers["Authorization"] = "Bearer " + "a" * 30
        health = (await client.get("/health")).json()
        assert health["protocol"] == "workbench-sandbox/1" and health["isolation_ready"] is False
        assert (await client.post("/sessions", json={"session_id": "a" * 64})).status_code == 503
        assert (
            await client.post("/sessions", content=b"x" * (4 * 1024 * 1024 + 1))
        ).status_code == 413


@pytest.mark.skipif(sys.platform == "linux", reason="Checks native Windows refusal only")
def test_gateway_startup_refuses_native_non_linux_host(tmp_path):
    with pytest.raises(RuntimeError, match="Linux"):
        with TestClient(create_gateway(GatewaySettings(token=SecretStr("a" * 30), root=tmp_path))):
            pytest.fail("Native Windows must not start an unisolated execution service")


def test_sandbox_paths_reject_traversal(tmp_path):
    for name in ("../escape", "/etc/passwd", "a/../../b", "a\\b"):
        with pytest.raises(DomainError):
            safe_path(tmp_path, name)


def test_sandbox_paths_reject_symlink_escape(tmp_path):
    try:
        (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("This Windows account lacks symlink privilege")
        raise
    with pytest.raises(DomainError):
        safe_path(tmp_path, "link/escape")


def test_sandbox_mounts_contract_never_grants_writable_host_workspace(tmp_path, monkeypatch):
    engine = SandboxEngine(tmp_path)
    if sys.platform != "linux":
        with pytest.raises(DomainError, match="Linux"):
            engine.argv(tmp_path, ["true"])
    # Validate argument construction without claiming a Linux runtime exists.
    monkeypatch.setattr("workbench.sandbox_gateway.engine.sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(
        "workbench.sandbox_gateway.engine.shutil.which", lambda _name: "/usr/bin/bwrap"
    )
    args = engine.argv(tmp_path, ["true"])
    assert "--clearenv" in args and "--unshare-all" in args
    assert "--bind" not in args and "--share-net" not in args
    assert args[args.index(str(tmp_path)) - 1] == "--ro-bind"


@pytest.mark.asyncio
async def test_file_import_conflicts_are_atomic_and_exports_preserve_hashes(tmp_path):
    engine = SandboxEngine(tmp_path)
    engine.ready = True  # File contract only; no command is executed in this test.
    identity = "a" * 64
    await engine.create(identity)
    await engine.files(identity, "write", "a.py", "original")
    result = await engine.import_files(
        identity, [exported("new.py", b"new"), exported("a.py", b"changed")]
    )
    assert result["status"] == "conflicted"
    assert not (engine.session(identity) / "files/new.py").exists()
    assert (await engine.files(identity, "read", "a.py"))["content"] == "original"
    result = await engine.import_files(
        identity, [exported("a.py", b"original"), exported("new.py", b"new")]
    )
    assert result["status"] == "imported"
    with pytest.raises(DomainError, match="哈希"):
        await engine.files(identity, "write", "a.py", "oops")
    payload = await engine.files(identity, "read", "new.py")
    store = ArtifactStore(tmp_path / "artifacts")
    ref = save_file(store, payload)
    assert read_file(store, ref) == b"new"
    (store.root / ref["storage_key"]).write_text("tampered")
    with pytest.raises(DomainError):
        read_file(store, ref)


@pytest.mark.asyncio
async def test_command_spawn_failure_settles_receipt_and_cleans_launch_file(tmp_path, monkeypatch):
    engine = SandboxEngine(tmp_path)
    engine.ready = True
    identity = "a" * 64
    await engine.create(identity)

    def reject(_identity):
        raise DomainError("sandbox_resource_limits", "委派不可用", 503)

    monkeypatch.setattr(engine.limits, "create", reject)
    monkeypatch.setattr(engine, "argv", lambda *_args, **_kwargs: ["never-executed"])
    result = await engine.command(identity, "one", ["true"])
    assert result["status"] == "failed" and result["reason"] == "sandbox_resource_limits"
    assert not list(engine.session(identity).glob("launch-*"))
    assert await engine.command(identity, "one", ["true"]) == result
    with pytest.raises(DomainError):
        await engine.command(identity, "one", ["false"])


def test_codex_events_require_complete_public_delivery_and_actual_terminal():
    events = [
        {"type": "item.completed", "item": {"type": "reasoning", "text": "PRIVATE"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "交付文件和验证"}},
        {"type": "turn.completed", "usage": {"input_tokens": 15, "output_tokens": 7}},
    ]
    content, usage, commands = parse_codex_output("\n".join(json.dumps(e) for e in events))
    assert (
        content == "交付文件和验证"
        and "PRIVATE" not in content
        and usage["input_tokens"] == 15
        and commands == []
    )
    with pytest.raises(DomainError):
        parse_codex_output(json.dumps(events[1]))
    with pytest.raises(DomainError):
        parse_codex_output('{"type":"turn.failed"}')


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ('<testsuite tests="0"/>', "no_tests_executed"),
        ('<testsuite tests="2" skipped="2"/>', "no_tests_executed"),
        ('<testsuite tests="2" failures="1"/>', "reported_failures"),
        ('<testsuites><testsuite tests="2"/></testsuites>', "reported_pass"),
        ('<!DOCTYPE evil><testsuite tests="2"/>', "invalid_test_report"),
    ],
)
def test_zero_tests_and_skips_are_not_test_pass(text, status):
    assert junit_report({"encoding": "utf-8", "content": text})["status"] == status
