"""Owned DOC fixtures through the real API, parser Job Object and local Docker.

Creates only a new directory below .runtime-inspection; never uses production
configuration, services, data, model keys or the business execution worker.
"""

import argparse
import asyncio
import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def guard_network():
    os.environ.update(
        OTEL_SDK_DISABLED="true",
        OTEL_TRACES_EXPORTER="none",
        OTEL_METRICS_EXPORTER="none",
        OTEL_LOGS_EXPORTER="none",
        DO_NOT_TRACK="1",
    )
    blocked = []
    connect, connect_ex, getaddrinfo = (
        socket.socket.connect,
        socket.socket.connect_ex,
        socket.getaddrinfo,
    )

    def check(host):
        if host in (None, "localhost", b"localhost"):
            return
        try:
            allowed = ipaddress.ip_address(
                host.decode() if isinstance(host, bytes) else host
            ).is_loopback
        except ValueError:
            allowed = False
        if not allowed:
            blocked.append(True)
            raise OSError("External networking is disabled for this verification")

    def guarded_connect(instance, address):
        if instance.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return connect(instance, address)

    def guarded_connect_ex(instance, address):
        if instance.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return connect_ex(instance, address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        check(host)
        return getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.getaddrinfo = guarded_getaddrinfo
    return blocked


class LocalDocker:
    def __init__(self, cli, config):
        from workbench.attachments.docker_support import local_daemon

        self.prefix = [cli, "--host", local_daemon(), "--config", str(config)]
        config.mkdir()
        self.environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "PATHEXT"}
        }

    async def call(self, *arguments):
        kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}
        process = await asyncio.create_subprocess_exec(
            *self.prefix,
            *arguments,
            env=self.environment,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **kwargs,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
        except BaseException:
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise
        if len(stdout) > 128 * 1024 or len(stderr) > 128 * 1024:
            raise RuntimeError("Docker verification output exceeded its bound")
        return process.returncode, stdout.decode("utf-8"), stderr.decode("utf-8")

    async def inspect(self, name):
        assert re.fullmatch(r"mac-doc-[0-9a-f-]{36}-[0-9]+", name)
        code, stdout, stderr = await self.call("container", "inspect", name)
        if code:
            if "no such container" in stderr.lower() or "no such object" in stderr.lower():
                return None
            raise RuntimeError("The local Docker daemon could not inspect the owned container")
        data = json.loads(stdout)[0]
        host = data["HostConfig"]
        return {
            "running": data["State"]["Running"],
            "image": data["Image"],
            "network": host["NetworkMode"],
            "read_only": host["ReadonlyRootfs"],
            "memory": host["Memory"],
            "memory_swap": host["MemorySwap"],
            "pids": host["PidsLimit"],
            "logging": host["LogConfig"]["Type"],
        }


def status(client, item):
    response = client.get(f"/api/attachments/{item['id']}/versions/1")
    assert response.status_code == 200
    return response.json()


async def finish_job(client, runner, item):
    deadline = time.monotonic() + 200
    while time.monotonic() < deadline:
        await runner.tick()
        item = status(client, item)
        if item["job"]["status"] in {"succeeded", "failed", "cancelled"}:
            return item
        await asyncio.sleep(0.05)
    raise AssertionError("Owned attachment parsing did not settle within its bound")


async def verify_sample(client, runner, database, settings, conversation, path):
    from workbench.attachments.context import bind_context
    from workbench.attachments.models import AttachmentRepresentation
    from workbench.attachments.service import representation_data
    from workbench.attachments.store import CONVERTED_DOCX_MIME
    from workbench.conversations.models import ConversationExecution
    from workbench.framework.context_policy import ContextPolicy
    from workbench.runtime.artifacts import ArtifactStore

    original = path.read_bytes()
    uploaded = client.post(
        f"/api/conversations/{conversation['id']}/attachments",
        files={"file": (path.name, original, "application/msword")},
    )
    assert uploaded.status_code == 201
    item = await finish_job(client, runner, uploaded.json())
    assert item["job"]["status"] == "succeeded", item["job"]
    assert item["status"] in {"ready", "partial"}
    representation = item["representation"]["id"]
    base = f"/api/attachments/{item['id']}/versions/1"
    downloaded = client.get(base + "/original")
    assert downloaded.status_code == 200 and downloaded.content == original
    manifest = client.get(base + "/representations/" + representation + "/manifest").json()
    content = client.get(base + "/representations/" + representation + "/content").json()
    markers = ["MAC RTF NORMAL 123" if "rtf" in path.name else "MAC DOC NORMAL 123", "ALPHA", "123"]
    assert all(marker in content["text"] for marker in markers)
    assert any(segment["kind"] == "table_cell" for segment in content["segments"])
    converted = [
        asset
        for asset in manifest["assets"]
        if asset.get("kind") == "converted_document" and asset.get("mime") == CONVERTED_DOCX_MIME
    ]
    assert len(converted) == 1
    derived = client.get(converted[0]["url"])
    assert derived.status_code == 200
    assert derived.headers["content-type"] == CONVERTED_DOCX_MIME
    assert derived.headers["content-disposition"].startswith("attachment;")
    assert ".docx" in derived.headers["content-disposition"]
    assert derived.headers["x-content-type-options"] == "nosniff"
    assert derived.headers["content-security-policy"] == "sandbox"
    converted_hash = hashlib.sha256(derived.content).hexdigest()
    assert converted_hash == converted[0]["sha256"]
    assert converted_hash == manifest["parser"]["conversion"]["converted_sha256"]
    assert manifest["parser"]["conversion"]["asset_id"] == converted[0]["asset_id"]
    assert manifest["parser"]["conversion"]["image"] == settings.attachment_doc_image
    assert manifest["parser"]["network"]["blocked_attempts"] == 0
    with database.transaction() as session:
        document = representation_data(
            runner.store, session.get(AttachmentRepresentation, representation)
        )
    limits = document["process_limits"]
    if os.name == "nt":
        assert limits == {
            "backend": "windows-job-object",
            "native_memory_hard_limit": True,
            "memory_limit_bytes": 4 * 1024**3,
            "active_process_limit": 8,
            "kill_on_close": True,
        }
    sent = client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={
            "content": "Keep owned DOC fixture as an unexecuted draft",
            "execute": False,
            "attachment_refs": [
                {
                    "attachment_id": item["id"],
                    "version_id": item["version_id"],
                    "representation_id": representation,
                }
            ],
        },
        headers={"Idempotency-Key": "owned-doc-" + path.name},
    )
    assert sent.status_code == 202
    with database.transaction() as session:
        execution = session.get(ConversationExecution, sent.json()["id"])
        assert execution.workflow_id is None
        refs = execution.inputs["attachment_refs"]
        assert refs[0]["representation_id"] == representation
        assert refs[0]["representation_sha256"] == item["representation"]["sha256"]
        sources, documents, media = bind_context(
            session, ArtifactStore(settings.resolved_artifact_dir()), refs, ContextPolicy()
        )
        assert len(sources) == len(documents) == 1 and not media
        assert all(marker in documents[0]["text"] for marker in markers)
    result = {
        "sample": path.name,
        "status": item["status"],
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "original_bytes_verified": True,
        "table_and_markers_verified": True,
        "converted_sha256": converted_hash,
        "converted_bytes": len(derived.content),
        "converted_download_verified": True,
        "frozen_context_verified": True,
        "process_limits": limits,
        "parser_network_attempts": 0,
        "conversion_fidelity": manifest["parser"]["conversion"]["fidelity"],
    }
    print(path.name + ": API/parser/Docker/CAS/freeze verified", flush=True)
    return result


async def verify_cancellation(client, runner, docker, conversation, output, image):
    sample = output / "cancel-owned.doc"
    paragraphs = "".join(
        r"\pard\fs20 MAC CANCEL OWNED PARAGRAPH "
        + str(number)
        + " bounded synthetic text"
        + r"\par "
        for number in range(30000)
    )
    original = (r"{\rtf1\ansi " + paragraphs + "}").encode("ascii")
    sample.write_bytes(original)
    uploaded = client.post(
        f"/api/conversations/{conversation['id']}/attachments",
        files={"file": (sample.name, original, "application/msword")},
    )
    assert uploaded.status_code == 201
    item = uploaded.json()
    name = "mac-doc-" + item["job"]["id"] + "-1"
    observed = None
    try:
        await runner.tick()
        for _ in range(150):
            # A previously terminal job may still be closing its process tree.
            # Keep driving the runner until its slot can claim this queued job.
            await runner.tick()
            observed = await docker.inspect(name)
            if observed and observed["running"]:
                break
            if status(client, item)["job"]["status"] not in {"queued", "running"}:
                raise AssertionError(
                    "Cancellation fixture finished before a live container was observed"
                )
            await asyncio.sleep(0.05)
        assert observed and observed["running"], "A real owned converter container was not observed"
        assert observed["image"] == image
        assert observed["network"] == "none" and observed["read_only"]
        assert observed["memory"] == observed["memory_swap"] == 768 * 1024**2
        assert observed["pids"] == 64 and observed["logging"] == "none"
        item = status(client, item)
        action = client.post(
            f"/api/attachment-jobs/{item['job']['id']}/actions",
            json={"action": "cancel", "expected_revision": item["job"]["revision"]},
        )
        assert action.status_code == 200
        item = await finish_job(client, runner, item)
        assert item["job"]["status"] == "cancelled" and item["representation"] is None
        # The terminal DB commit can precede finally cleanup; wait for both.
        await asyncio.gather(*tuple(runner.tasks))
        assert await docker.inspect(name) is None
        assert client.get(f"/api/attachments/{item['id']}/versions/1/original").content == original
        print("Cancellation: observed live converter, API cancelled, container removed", flush=True)
        return {
            "real_container_observed": True,
            "container_policy": observed,
            "api_cancel_verified": True,
            "container_removed": True,
            "representation_not_published": True,
            "original_bytes_verified": True,
        }
    finally:
        await runner.close()
        # Emergency cleanup is confined to this one test-owned job name. It is
        # not counted as proof that the runner's own cleanup succeeded above.
        if await docker.inspect(name) is not None:
            await docker.call("rm", "--force", name)


async def verify(args):
    blocked = guard_network()
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from sqlalchemy import func, select

    from workbench.attachments.docker_support import resolve_docker_cli
    from workbench.attachments.jobs import AttachmentJobRunner
    from workbench.config import Settings
    from workbench.db import Database
    from workbench.main import create_app
    from workbench.runtime.models import AgentRun, IssueRun, RunStep, StepAttempt, WorkflowRun

    output = args.output.resolve()
    if (
        not output.is_relative_to(ROOT.parent / ".runtime-inspection")
        or output.exists()
        or not args.python.is_file()
        or any(not path.is_file() for path in args.sample)
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", args.image)
    ):
        raise RuntimeError(
            "Require owned fixtures, parser, pinned image and a new inspection directory"
        )
    cli = resolve_docker_cli(args.docker_cli)
    assert cli, "No trusted local Docker CLI is available"
    output.mkdir(parents=True)
    settings = Settings(
        _env_file=None,
        database_url="sqlite:///" + str(output / "check.db"),
        artifact_dir=output / "artifacts",
        credential_key_file=output / "key",
        api_token=SecretStr(""),
        credential_key=SecretStr(""),
        model_api_key=SecretStr(""),
        model_name="",
        extension_modules=[],
        attachment_parser_python=args.python.resolve(),
        attachment_model_dir=args.models.resolve(),
        attachment_docker_cli=Path(cli),
        attachment_doc_image=args.image,
        attachment_timeout_seconds=180,
    )
    assert not settings.live_ready
    database = Database(settings.resolved_database_url())
    runner = AttachmentJobRunner(database, settings)
    docker = LocalDocker(cli, output / "docker-client-empty")
    report = {"image": args.image, "samples": []}
    try:
        with TestClient(create_app(settings, database, seed=True)) as client:
            agent = client.get("/api/agents").json()[0]
            response = client.post(
                "/api/conversations",
                json={
                    "kind": "private",
                    "title": "Owned DOC pipeline",
                    "members": [
                        {
                            "agent_version_id": agent["version_id"],
                            "alias": "Reader",
                        }
                    ],
                },
            )
            assert response.status_code == 201
            conversation = response.json()
            for path in args.sample:
                report["samples"].append(
                    await verify_sample(client, runner, database, settings, conversation, path)
                )
                (output / "doc-pipeline.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            report["cancellation"] = await verify_cancellation(
                client, runner, docker, conversation, output, args.image
            )
            with database.transaction() as session:
                counts = {
                    model.__tablename__: session.scalar(select(func.count()).select_from(model))
                    for model in (WorkflowRun, IssueRun, AgentRun, RunStep, StepAttempt)
                }
            assert not any(counts.values())
            assert not blocked
            report.update(business_model_task_counts=counts, main_external_attempts=len(blocked))
            (output / "doc-pipeline.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    finally:
        await runner.close()
        database.close()
    print("DOC pipeline complete; model/business tasks=0; external attempts=0", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", action="append", type=Path, required=True)
    for field in ("python", "models", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--docker-cli", type=Path)
    asyncio.run(verify(parser.parse_args()))


if __name__ == "__main__":
    main()
