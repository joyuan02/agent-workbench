import hashlib
import json
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from workbench.sandbox_gateway.docker_engine import DockerSandboxEngine
from workbench.sandbox_gateway.engine import SandboxEngine
from workbench.sandbox_gateway.main import GatewaySettings, create_gateway


@pytest.mark.asyncio
async def test_streamed_binary_input_is_bounded_hash_checked_and_immutable(tmp_path):
    app = create_gateway(
        GatewaySettings(
            token=SecretStr("x" * 30),
            root=tmp_path,
            backend="docker",
            docker_image="sha256:" + "a" * 64,
        )
    )
    engine = app.state.engine
    engine.ready = True
    identity = "a" * 64
    await engine.create(identity)
    body = b"OWNED_BINARY\x00" * (200000)
    sha = hashlib.sha256(body).hexdigest()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer " + "x" * 30},
    ) as client:
        path = f"/sessions/{identity}/inputs"
        params = {"path": "inputs/attachments/owned.bin", "sha256": sha}
        response = await client.post(path, params=params, content=body)
        assert response.status_code == 200, response.text
        assert response.json()["readonly"] and response.json()["bytes"] == len(body)
        assert (await client.post(path, params=params, content=body)).json()["reused"]
        wrong = await client.post(
            path, params={"path": "inputs/bad.bin", "sha256": "b" * 64}, content=body
        )
        assert (
            wrong.status_code == 409 and not (tmp_path / identity / "files/inputs/bad.bin").exists()
        )
        outside = await client.post(
            path, params={"path": "inputs/../../outside", "sha256": sha}, content=body
        )
        assert outside.status_code == 422
        mutate = await client.post(
            f"/sessions/{identity}/files",
            json={
                "path": "inputs/attachments/owned.bin",
                "content": "changed",
                "expected_hash": sha,
            },
        )
        assert mutate.status_code == 403
        different = await client.post(
            path,
            params={"path": params["path"], "sha256": hashlib.sha256(b"changed").hexdigest()},
            content=b"changed",
        )
        assert different.status_code == 409
    assert not list((tmp_path / identity).glob("upload-*.pending"))
    assert (tmp_path / identity / "files/inputs/attachments/owned.bin").read_bytes() == body


@pytest.mark.asyncio
async def test_cancel_cannot_target_another_session_operation(tmp_path, monkeypatch):
    app = create_gateway(
        GatewaySettings(
            token=SecretStr("x" * 30),
            root=tmp_path,
            backend="docker",
            docker_image="sha256:" + "a" * 64,
        )
    )
    engine = app.state.engine
    engine.ready = True
    first, second = "a" * 64, "b" * 64
    await engine.create(first)
    await engine.create(second)
    (tmp_path / first / "commands/op.json").write_text(json.dumps({"status": "running"}))
    called = []

    async def cancel(identity):
        called.append(identity)
        return {"stop_confirmed": True}

    monkeypatch.setattr(engine, "cancel", cancel)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer " + "x" * 30},
    ) as client:
        assert (
            await client.post(f"/sessions/{second}/commands/op/cancel", json={})
        ).status_code == 404
        assert not called
        assert (
            await client.post(f"/sessions/{first}/commands/op/cancel", json={})
        ).status_code == 200


def test_docker_boundary_only_mounts_explicit_inputs_and_pinned_image(tmp_path):
    engine = DockerSandboxEngine(tmp_path, "sha256:" + "a" * 64)
    engine.cli = str(Path("C:/docker/docker.exe"))
    inputs = tmp_path / "session/files"
    (inputs / "inputs").mkdir(parents=True)
    argv = engine.argv(inputs, ["/usr/bin/python3", "/runner.py"])
    assert (
        "--read-only" in argv
        and "--cap-drop" in argv
        and argv[argv.index("--network") + 1] == "none"
    )
    assert "WORKBENCH_READONLY_INPUTS=1" in argv
    mounts = [argv[i + 1] for i, value in enumerate(argv) if value == "--mount"]
    assert len(mounts) == 3 and all("readonly" in m for m in mounts)
    assert all("docker.sock" not in m and ".env" not in m for m in mounts)


@pytest.mark.asyncio
async def test_native_workspace_digest_binds_readonly_inputs_and_restart_never_replays(tmp_path):
    engine = SandboxEngine(tmp_path)
    engine.protected_inputs = True
    engine.ready = True
    identity = "a" * 64
    await engine.create(identity)
    root = tmp_path / identity
    (root / "files/inputs").mkdir()
    path = root / "files/inputs/source.bin"
    path.write_bytes(b"original")
    first = engine.workspace_hash(identity, [])
    path.write_bytes(b"different")
    assert engine.workspace_hash(identity, []) != first
    (root / "commands/interrupted.json").write_text(
        json.dumps({"status": "running", "request_hash": "frozen"})
    )
    (root / "commands/completed.json").write_text(
        json.dumps({"status": "succeeded", "request_hash": "saved"})
    )
    engine.recover()
    assert engine.recovered_operations == 1
    interrupted = json.loads((root / "commands/interrupted.json").read_text(encoding="utf-8"))
    completed = json.loads((root / "commands/completed.json").read_text(encoding="utf-8"))
    assert interrupted["status"] == "unknown"
    assert completed["status"] == "succeeded"
    assert path.read_bytes() == b"different" and not engine.processes


def test_engineering_code_arguments_and_stdin_preserve_exact_whitespace():
    from workbench.resources.gateway import WorkspaceRun, WorkspaceWrite
    from workbench.sandbox_gateway.main import Command, FileWrite

    code = "  indented\n\n"
    assert WorkspaceWrite(path="main.py", content=code).content == code
    assert FileWrite(path="main.py", content=code).content == code
    assert WorkspaceRun(argv=["python", "-c", code]).argv[-1] == code
    parsed = Command(operation_id="own-code", argv=["python", "-c", code], stdin=code)
    assert parsed.argv[-1] == code and parsed.stdin == code
