"""Binary originals, exact source selection and recoverable parsing use isolated fixtures."""

import asyncio
import base64
import hashlib
import io
import json
import os
import sys
import zipfile
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from workbench.attachments.jobs import AttachmentJobRunner
from workbench.attachments.models import AttachmentJob, AttachmentRepresentation, AttachmentVersion
from workbench.attachments.schemas import ParseOptions
from workbench.attachments.service import checked_selector, freeze_refs, read_frozen
from workbench.attachments.store import BlobStore
from workbench.common import now
from workbench.errors import DomainError, LeaseLost
from workbench.request_limits import RequestBodyLimit


def room(client):
    agent = client.get("/api/agents").json()[0]
    response = client.post(
        "/api/conversations",
        json={
            "kind": "private",
            "title": "附件隔离测试",
            "members": [{"agent_version_id": agent["version_id"]}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def upload(client, source, *, name="facts.txt", body=b"one\ntwo", key="upload", **fields):
    return client.post(
        f"/api/conversations/{source['id']}/attachments",
        files={"file": (name, body, "application/octet-stream")},
        data=fields,
        headers={"Idempotency-Key": key},
    )


def document(*texts, assets=None):
    return {
        "schema_version": 1,
        "format": "txt",
        "page_count": len(texts),
        "status": "ready",
        "complete": True,
        "parser": {"id": "fixture", "version": "1"},
        "segments": [
            {
                "id": f"segment-{index}",
                "kind": "text",
                "locator": {"page": index},
                "text": text,
                "asset_ids": [f"asset-{index}"],
            }
            for index, text in enumerate(texts, 1)
        ],
        "coverage": {"complete": True},
        "warnings": [],
        "assets": assets or [],
    }


def publish(database, settings, parsed):
    runner = AttachmentJobRunner(database, settings)
    lease = runner.claim()
    assert lease is not None
    runner.finish(lease, status="succeeded", document=parsed)
    with database.transaction() as session:
        return session.get(AttachmentVersion, lease.version_id).current_representation_id


def ref(value, representation=None, **extra):
    return {
        "attachment_id": value["id"],
        "version_id": value["version_id"],
        "representation_id": representation,
        **extra,
    }


def test_binary_original_is_preserved_and_legacy_text_material_still_works(client):
    source = room(client)
    body = b"%PDF-1.7\n\x00\xff binary fixture"
    response = upload(client, source, name="原件.pdf", body=body)
    assert response.status_code == 201, response.text
    value = response.json()
    assert value["status"] == "queued" and value["size"] == len(body)
    assert value["representation"] is None
    original = client.get(f"/api/attachments/{value['id']}/versions/1/original")
    assert original.content == body
    assert original.headers["content-type"] == "application/pdf"
    assert original.headers["content-security-policy"] == "sandbox"
    legacy = client.post(
        f"/api/conversations/{source['id']}/materials",
        json={"name": "legacy.md", "content": "旧文本原文"},
    )
    assert legacy.status_code == 201
    assert client.get(f"/api/materials/{legacy.json()['id']}/download").text == "旧文本原文"


def test_upload_idempotency_and_versions_never_replace_the_original(client):
    source = room(client)
    first = upload(client, source).json()
    again = upload(client, source).json()
    assert first["version_id"] == again["version_id"]
    assert upload(client, source, body=b"changed").status_code == 409
    second = upload(
        client,
        source,
        name="replacement.csv",
        body=b"a,b\n1,2",
        key="version-two",
        attachment_id=first["id"],
        expected_version="1",
    )
    assert second.status_code == 201, second.text
    assert second.json()["version"] == 2 and second.json()["name"] == "replacement.csv"
    assert (
        upload(
            client, source, key="stale", attachment_id=first["id"], expected_version="1"
        ).status_code
        == 409
    )
    assert client.get(f"/api/attachments/{first['id']}/versions/1/original").content == b"one\ntwo"


@pytest.mark.parametrize("name", ["bad.exe", "../bad.txt", "bad\\name.txt", "bad:stream.txt"])
def test_invalid_upload_names_do_not_create_jobs(client, database, name):
    response = upload(client, room(client), name=name)
    assert response.status_code in (415, 422)
    with database.transaction() as session:
        assert session.scalar(select(AttachmentJob)) is None


def test_upload_options_cannot_inject_paths_models_or_commands(client):
    source = room(client)
    assert upload(client, source, options='{"asset_dir":"C:/elsewhere"}').status_code == 422
    assert upload(client, source, options='{"model":"paid-model"}').status_code == 422
    assert ParseOptions().ocr is True


@pytest.mark.parametrize(
    "suffix", ["py", "js", "ts", "tsx", "yaml", "yml", "xml", "html", "css", "log"]
)
def test_legacy_code_text_suffixes_remain_uploadable(client, suffix):
    assert upload(client, room(client), name="source." + suffix).status_code == 201


def test_frozen_pending_never_silently_adopts_a_later_representation(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    store = BlobStore(settings.resolved_attachment_dir())
    with database.transaction() as session:
        frozen = freeze_refs(session, source["id"], [ref(value)], store, require_ready=False)[0]
    assert frozen["representation_id"] is None and frozen["frozen"] is True
    publish(database, settings, document("ready later"))
    with database.transaction() as session:
        with pytest.raises(DomainError, match="尚未准备"):
            freeze_refs(session, source["id"], [frozen], store)
        fresh = freeze_refs(session, source["id"], [ref(value)], store)[0]
        assert fresh["representation_id"] and fresh["version"] == 1


def test_read_scope_cursor_and_hash_are_bound_to_the_same_representation(
    client, database, settings
):
    source = room(client)
    value = upload(client, source).json()
    representation = publish(database, settings, document("a" * 20000, "PAGE TWO PRIVATE"))
    store = BlobStore(settings.resolved_attachment_dir())
    with database.transaction() as session:
        frozen = freeze_refs(
            session, source["id"], [ref(value, representation, selector={"pages": [1]})], store
        )[0]
        page = read_frozen(session, store, frozen)
        assert len(page["text"]) == 16000 and page["next_cursor"]
        assert "PAGE TWO PRIVATE" not in page["text"]
        rest = read_frozen(session, store, frozen, cursor=page["next_cursor"])
        assert rest["text"] == "a" * 4000 and rest["next_cursor"] is None
        with pytest.raises(DomainError, match="超出"):
            read_frozen(session, store, frozen, selector={"pages": [2]})
        with pytest.raises(DomainError, match="游标"):
            read_frozen(
                session,
                store,
                frozen,
                cursor=page["next_cursor"],
                selector={"segment_ids": ["segment-1"]},
            )
        with pytest.raises(DomainError, match="校验"):
            read_frozen(session, store, {**frozen, "sha256": "0" * 64})
    manifest = client.get(
        f"/api/attachments/{value['id']}/versions/1/representations/{representation}/manifest"
    )
    assert manifest.status_code == 200
    assert all("text" not in segment for segment in manifest.json()["segments"])


def test_frozen_references_deduplicate_and_reject_other_conversation(client, database, settings):
    first, second = room(client), room(client)
    value = upload(client, first).json()
    representation = publish(database, settings, document("body"))
    store = BlobStore(settings.resolved_attachment_dir())
    many = [ref(value, representation)] + [
        ref(upload(client, first, key="many-" + str(index), body=f"unique {index}".encode()).json())
        for index in range(20)
    ]
    with database.transaction() as session:
        assert len(freeze_refs(session, first["id"], [ref(value, representation)] * 30, store)) == 1
        with pytest.raises(DomainError, match="未获准"):
            freeze_refs(session, second["id"], [ref(value, representation)], store)
        with pytest.raises(DomainError, match="20"):
            freeze_refs(session, first["id"], many, require_ready=False)


def test_partial_image_pagination_does_not_claim_complete_parsing(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    parsed = document("")
    parsed.update(
        status="partial", complete=False, coverage={"text": "unavailable", "images": "complete"}
    )
    parsed["segments"][0]["kind"] = "image"
    parsed["warnings"] = [{"code": "ocr_unavailable", "message": "OCR未就绪，原件保留"}]
    representation = publish(database, settings, parsed)
    store = BlobStore(settings.resolved_attachment_dir())
    with database.transaction() as session:
        frozen = freeze_refs(session, source["id"], [ref(value, representation)], store)[0]
        result = read_frozen(session, store, frozen)
    assert result["text"] == ""
    assert result["complete"] is True and result["pagination_complete"] is True
    assert result["parser_complete"] is False and result["parser_status"] == "partial"


def test_same_document_source_cannot_be_frozen_twice_with_conflicting_scopes(
    client, database, settings
):
    source = room(client)
    value = upload(client, source).json()
    representation = publish(database, settings, document("first", "second"))
    store = BlobStore(settings.resolved_attachment_dir())
    with database.transaction() as session:
        with pytest.raises(DomainError) as error:
            freeze_refs(
                session,
                source["id"],
                [
                    ref(value, representation, selector={"pages": [1]}),
                    ref(value, representation, selector={"pages": [2]}),
                ],
                store,
            )
        assert error.value.code == "attachment_source_collision"
        with pytest.raises(DomainError) as error:
            freeze_refs(
                session,
                source["id"],
                [ref(value, representation), ref(value, representation, include_images=True)],
                store,
            )
        assert error.value.code == "attachment_source_collision"


def test_invalid_selector_becomes_domain_error_instead_of_type_crash():
    for value in [False, [], {"pages": [0]}, {"unknown": True}, {"cell_range": "A0"}]:
        with pytest.raises(DomainError):
            checked_selector(value)


def test_all_allowed_visual_assets_return_independently_of_text_cursor(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    store = BlobStore(settings.resolved_attachment_dir())
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aNecAAAAASUVORK5CYII="
    )
    sha256, key = store.write_bytes(png)
    assets = [
        {
            "asset_id": f"asset-{number}",
            "id": f"asset-{number}",
            "storage_key": key,
            "sha256": sha256,
            "mime": "image/png",
            "size": len(png),
            "locator": {"page": number},
        }
        for number in (1, 2, 3)
    ]
    representation = publish(
        database, settings, document("first", "second", "SECRET THIRD", assets=assets)
    )
    with database.transaction() as session:
        frozen = freeze_refs(
            session,
            source["id"],
            [ref(value, representation, selector={"pages": [1, 2]}, include_images=True)],
            store,
        )[0]
        read = read_frozen(session, store, frozen, max_chars=1)
        assert len(read["text"]) == 1
        assert {item["asset_id"] for item in read["assets"]} == {"asset-1", "asset-2"}


def test_multi_page_blocks_and_anchor_only_images_never_expand_frozen_ranges(
    client, database, settings
):
    source = room(client)
    value = upload(client, source).json()
    parsed = document("both pages", "single page")
    parsed["segments"][0]["locator"] = {"pages": [1, 2]}
    representation = publish(database, settings, parsed)
    store = BlobStore(settings.resolved_attachment_dir())
    with database.transaction() as session:
        frozen = freeze_refs(
            session, source["id"], [ref(value, representation, selector={"pages": [2]})], store
        )[0]
        assert read_frozen(session, store, frozen)["text"] == "single page"
        both = freeze_refs(
            session, source["id"], [ref(value, representation, selector={"pages": [1, 2]})], store
        )[0]
        assert "both pages" in read_frozen(session, store, both)["text"]
    from workbench.attachments.service import matches

    assert not matches(
        {"kind": "picture", "locator": {"sheet": "S", "cell": "A1"}},
        {"sheet": "S", "cell_range": "A1:B2"},
    )
    assert matches(
        {"kind": "picture", "locator": {"sheet": "S", "range": "A1:B2"}},
        {"sheet": "S", "cell_range": "A1:B2"},
    )


def test_job_revision_cancel_and_retry_publish_new_immutable_representation(
    client, database, settings
):
    source = room(client)
    value = upload(client, source).json()
    first_representation = publish(database, settings, document("first version"))
    current = client.get(f"/api/attachments/{value['id']}/versions/1").json()
    job = current["job"]
    assert (
        client.post(
            f"/api/attachment-jobs/{job['id']}/actions",
            json={"action": "retry", "expected_revision": 1},
        ).status_code
        == 409
    )
    retried = client.post(
        f"/api/attachment-jobs/{job['id']}/actions",
        json={"action": "retry", "expected_revision": job["revision"]},
    )
    assert retried.status_code == 200, retried.text
    second_representation = publish(database, settings, document("new version"))
    assert second_representation != first_representation
    store = BlobStore(settings.resolved_attachment_dir())
    with database.transaction() as session:
        frozen = freeze_refs(session, source["id"], [ref(value, first_representation)], store)[0]
        assert read_frozen(session, store, frozen)["text"] == "first version"
        assert len(list(session.scalars(select(AttachmentRepresentation)))) == 2


def test_stale_lease_cannot_publish_after_reclaim_and_cancel_wins(client, database, settings):
    value = upload(client, room(client)).json()
    first_runner, second_runner = (
        AttachmentJobRunner(database, settings),
        AttachmentJobRunner(database, settings),
    )
    first = first_runner.claim()
    with database.transaction() as session:
        session.get(AttachmentJob, first.job_id).lease_expires_at = now() - 1
    second = second_runner.claim()
    assert second.token > first.token
    with pytest.raises(LeaseLost):
        first_runner.finish(first, status="succeeded", document=document("stale result"))
    with database.transaction() as session:
        job = session.get(AttachmentJob, second.job_id)
        job.status = "cancel_requested"
    second_runner.finish(second, status="succeeded", document=document("cancelled result"))
    with database.transaction() as session:
        assert session.get(AttachmentJob, second.job_id).status == "cancelled"
        assert session.get(AttachmentVersion, value["version_id"]).current_representation_id is None


@pytest.mark.asyncio
async def test_attachment_body_guard_counts_chunks_without_buffering_the_request():
    observed, sent = [], []
    messages = [
        {"type": "http.request", "body": b"123456", "more_body": True},
        {"type": "http.request", "body": b"123456", "more_body": False},
    ]

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    async def app(scope, receive, send):
        observed.append((await receive())["body"])
        await receive()

    await RequestBodyLimit(app, limit=10)(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/conversations/example/attachments",
            "headers": [],
        },
        receive,
        send,
    )
    assert observed == [b"123456"]
    assert sent[0]["status"] == 413


@pytest.mark.asyncio
async def test_static_text_job_runs_only_the_local_parser_subprocess(client, database, settings):
    value = upload(client, room(client), body="本机原文\n第二行".encode()).json()
    runner = AttachmentJobRunner(database, settings)
    try:
        for _ in range(120):
            await runner.tick()
            with database.transaction() as session:
                status = session.get(AttachmentJob, value["job"]["id"]).status
            if status not in {"queued", "running"}:
                break
            await asyncio.sleep(0.1)
        assert status == "succeeded"
        current = client.get(f"/api/attachments/{value['id']}/versions/1").json()
        assert current["representation"]["status"] == "ready"
    finally:
        await runner.close()


def test_chunked_api_upload_is_rejected_before_a_version_is_committed(
    client, database, monkeypatch
):
    import workbench.request_limits as limits

    monkeypatch.setattr(limits, "ATTACHMENT_BODY_BYTES", 1024)
    source = room(client)
    chunks = [
        b'--fixture\r\nContent-Disposition: form-data; name="file"; filename="large.txt"\r\nContent-Type: text/plain\r\n\r\n',
        b"x" * 2048,
        b"\r\n--fixture--\r\n",
    ]
    response = client.post(
        f"/api/conversations/{source['id']}/attachments",
        content=iter(chunks),
        headers={"Content-Type": "multipart/form-data; boundary=fixture"},
    )
    assert response.status_code == 413, response.text
    with database.transaction() as session:
        assert session.scalar(select(AttachmentVersion)) is None


@pytest.mark.parametrize("action", ["cancel", "timeout", "shutdown"])
@pytest.mark.asyncio
async def test_parser_child_is_stopped_and_original_survives_control_actions(
    client, database, settings, monkeypatch, action
):
    source = room(client)
    value = upload(client, source, body=b"unchanged original").json()
    children = []
    original_spawn = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        if "workbench.attachments.parser_cli" in args:
            child = await original_spawn(
                sys.executable, "-c", "import time; time.sleep(30)", **kwargs
            )
            children.append(child)
            return child
        return await original_spawn(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    if action == "timeout":
        settings.attachment_timeout_seconds = 0.01
    runner = AttachmentJobRunner(database, settings)
    try:
        await runner.tick()
        for _ in range(40):
            if children:
                break
            await asyncio.sleep(0.05)
        assert children
        if action == "cancel":
            job = client.get(f"/api/attachments/{value['id']}/versions/1").json()["job"]
            cancelled = client.post(
                f"/api/attachment-jobs/{job['id']}/actions",
                json={"action": "cancel", "expected_revision": job["revision"]},
            )
            assert cancelled.status_code == 200
        elif action == "shutdown":
            await runner.close()
        for _ in range(100):
            if action != "shutdown":
                await runner.tick()
            with database.transaction() as session:
                settled = session.get(AttachmentJob, value["job"]["id"]).status in {
                    "cancelled",
                    "failed",
                    "succeeded",
                }
            # Child exit and the job's terminal commit are separate events.
            if children[0].returncode is not None and (action == "shutdown" or settled):
                break
            await asyncio.sleep(0.05)
        assert children[0].returncode is not None
        with database.transaction() as session:
            job = session.get(AttachmentJob, value["job"]["id"])
            if action == "cancel":
                assert job.status == "cancelled"
            elif action == "timeout":
                assert job.status == "failed" and job.error_code == "attachment_timeout"
            else:
                assert job.status == "running"
                job.lease_expires_at = now() - 1
        if action == "shutdown":
            recovered = AttachmentJobRunner(database, settings).claim()
            assert recovered and recovered.token > 1
        assert (
            client.get(f"/api/attachments/{value['id']}/versions/1/original").content
            == b"unchanged original"
        )
    finally:
        await runner.close()


@pytest.mark.parametrize("failure", ["create", "assign", "resume"])
@pytest.mark.asyncio
async def test_native_limit_failure_stops_parser_and_cannot_publish(
    client, database, settings, monkeypatch, tmp_path, failure
):
    import workbench.attachments.jobs as jobs

    value = upload(client, room(client), body=b"preserved after limit failure").json()
    children, closed = [], []
    original_spawn = asyncio.create_subprocess_exec
    marker = tmp_path / "must-not-run"

    class FailingLimits:
        def attach(self, pid):
            if failure == "assign":
                raise DomainError("attachment_process_limits_assign_5", "fixed failure")

        def resume(self, pid):
            raise DomainError("attachment_process_limits_resume_5", "fixed failure")

        def close(self):
            closed.append(True)

    def factory():
        if failure == "create":
            raise DomainError("attachment_process_limits_create_5", "fixed failure")
        return FailingLimits()

    async def spawn(*args, **kwargs):
        if "workbench.attachments.parser_cli" in args:
            child = await original_spawn(
                sys.executable,
                "-c",
                "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(30)",
                str(marker),
                **kwargs,
            )
            children.append(child)
            return child
        return await original_spawn(*args, **kwargs)

    monkeypatch.setattr(jobs, "create_process_limits", factory)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    runner = AttachmentJobRunner(database, settings)
    try:
        await runner.tick()
        for _ in range(100):
            with database.transaction() as session:
                job = session.get(AttachmentJob, value["job"]["id"])
                settled = job.status == "failed"
            if settled and all(child.returncode is not None for child in children):
                break
            await asyncio.sleep(0.05)
        with database.transaction() as session:
            job = session.get(AttachmentJob, value["job"]["id"])
            assert job.status == "failed"
            assert job.error_code == f"attachment_process_limits_{failure}_5"
            assert job.representation_id is None
            assert session.scalar(select(AttachmentRepresentation)) is None
        if failure == "create":
            assert children == []
        else:
            assert children and closed
            assert all(child.returncode is not None for child in children)
        if sys.platform == "win32":
            assert not marker.exists()  # Attach/resume failure never ran Python.
        assert client.get(f"/api/attachments/{value['id']}/versions/1/original").content == (
            b"preserved after limit failure"
        )
    finally:
        await runner.close()


@pytest.mark.parametrize(
    ("parser_code", "message", "expected"),
    [
        (
            "legacy_doc_converter_unavailable",
            "旧DOC转换需要本机受限LibreOffice容器及固定镜像；当前不可用，未调用宿主Office。",
            "受限LibreOffice容器及固定镜像",
        ),
        (
            "dependency_unavailable",
            "解析依赖 python-docx 未安装或无法加载。",
            "解析依赖 python-docx 未安装或无法加载。",
        ),
        (
            "dependency_unavailable",
            "private body C:\\private\\credential.txt traceback-secret",
            "本机解析依赖未安装或无法加载",
        ),
        ("unknown_error", "private body traceback-secret", "解析未完成"),
    ],
)
def test_parser_environment_failures_have_safe_actionable_api_guidance(
    client, database, settings, parser_code, message, expected
):
    source = room(client)
    value = upload(client, source, name="old.doc").json()
    runner = AttachmentJobRunner(database, settings)
    lease = runner.claim()
    parsed = document()
    parsed.update(status="unavailable", complete=False)
    parsed["error"] = {"code": parser_code, "message": message}
    runner.finish(lease, status="failed", document=parsed, code="attachment_unavailable")
    response = client.get(f"/api/attachments/{value['id']}/versions/1")
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "unavailable"
    assert expected in result["job"]["error"]["message"]
    assert len(result["job"]["error"]["message"]) <= 240
    assert "traceback-secret" not in response.text and "credential.txt" not in response.text
    listed = client.get(f"/api/conversations/{source['id']}/attachments").json()
    assert expected in listed[0]["job"]["error"]["message"]


@pytest.mark.asyncio
async def test_doc_job_injects_only_the_trusted_cli_and_cleanup_reuses_it(
    client, database, settings, monkeypatch, tmp_path
):
    from workbench.attachments.docker_support import local_daemon

    cli = tmp_path / ("docker.exe" if os.name == "nt" else "docker")
    cli.touch()
    cli.chmod(0o700)
    settings.attachment_docker_cli = cli
    settings.attachment_doc_image = "sha256:" + "a" * 64
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setenv("MAC_ATTACHMENT_DOCKER_CLI", "untrusted-parent-value")
    monkeypatch.setenv("DOCKER_HOST", "tcp://untrusted.invalid:2375")
    monkeypatch.setenv("DOCKER_CONTEXT", "untrusted-context")
    environments, cleanups = [], []
    original_spawn = asyncio.create_subprocess_exec
    parsed = document("converted fixture")
    parsed["format"] = "doc"

    class Cleaned:
        returncode = 0

        async def wait(self):
            return 0

    async def spawn(*args, **kwargs):
        if "workbench.attachments.parser_cli" in args:
            environments.append(dict(kwargs["env"]))
            output = args[args.index("--output") + 1]
            return await original_spawn(
                sys.executable,
                "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2],encoding='utf-8')",
                output,
                json.dumps(parsed),
                **kwargs,
            )
        if args[0] == str(cli.resolve()):
            cleanups.append((args, kwargs))
            return Cleaned()
        return await original_spawn(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    value = upload(client, room(client), name="old.doc").json()
    runner = AttachmentJobRunner(database, settings)
    try:
        await runner._execute(runner.claim())
        with database.transaction() as session:
            assert session.get(AttachmentJob, value["job"]["id"]).status == "succeeded"
        assert len(environments) == 1 and cleanups
        environment = environments[0]
        assert environment["MAC_ATTACHMENT_DOCKER_CLI"] == str(cli.resolve())
        assert environment["MAC_ATTACHMENT_DOC_IMAGE"] == settings.attachment_doc_image
        name = environment["MAC_ATTACHMENT_DOC_CONTAINER_NAME"]
        assert name.startswith("mac-doc-")
        assert "DOCKER_HOST" not in environment and "DOCKER_CONTEXT" not in environment
        for argv, kwargs in cleanups:
            assert argv[0] == environment["MAC_ATTACHMENT_DOCKER_CLI"]
            assert argv[argv.index("--host") + 1] == local_daemon()
            assert argv[-3:] == ("rm", "--force", name)
            assert "--config" in argv
            assert "DOCKER_HOST" not in kwargs["env"]
            assert "DOCKER_CONTEXT" not in kwargs["env"]
        count = len(cleanups)
        await runner._cleanup_doc("../../unrelated", str(cli))
        assert len(cleanups) == count
    finally:
        await runner.close()


def test_upload_cannot_supply_a_docker_cli_or_daemon(client):
    response = upload(
        client,
        room(client),
        options=json.dumps({"docker_cli": "untrusted", "docker_host": "tcp://untrusted:2375"}),
    )
    assert response.status_code == 422


def test_converted_docx_keeps_exact_bytes_download_name_and_never_becomes_a_vision_image(
    client, database, settings, monkeypatch, tmp_path
):
    import workbench.attachments.jobs as jobs
    from workbench.attachments.context import media_messages
    from workbench.attachments.store import CONVERTED_DOCX_MIME

    source = room(client)
    value = upload(client, source, name="old.doc").json()
    runner = AttachmentJobRunner(database, settings)
    lease = runner.claim()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("word/document.xml", "<document>exact converted fixture</document>")
    body = stream.getvalue()
    digest = hashlib.sha256(body).hexdigest()
    directory = tmp_path / "parsed" / "assets"
    directory.mkdir(parents=True)
    (directory / "converted.docx").write_bytes(body)
    parsed = document("")
    parsed["format"] = "doc"
    parsed["segments"][0].update(
        kind="converted_document",
        locator={"derived": "converted_docx"},
        asset_ids=["converted-docx"],
    )
    parsed["assets"] = [
        {
            "asset_id": "converted-docx",
            "path": "assets/converted.docx",
            "kind": "converted_document",
            "mime": CONVERTED_DOCX_MIME,
            "sha256": digest,
            "size": len(body),
            "locator": {"derived": "converted_docx"},
        }
    ]
    parsed["parser"]["conversion"] = {"converted_sha256": digest, "asset_id": "converted-docx"}
    output = directory.parent / "result.json"
    output.write_text(json.dumps(parsed), encoding="utf-8")
    # Exercise the distinct document limit without allocating a 50 MiB fixture.
    monkeypatch.setattr(jobs, "MAX_IMAGE_BYTES", 16)
    monkeypatch.setattr(jobs, "MAX_UPLOAD_BYTES", len(body))
    collected = runner._collect(output)
    assert collected["assets"][0]["sha256"] == digest
    assert "path" not in collected["assets"][0]
    runner.finish(lease, status="succeeded", document=collected)
    with database.transaction() as session:
        representation = session.get(
            AttachmentVersion, value["version_id"]
        ).current_representation_id
        frozen = freeze_refs(
            session,
            source["id"],
            [ref(value, representation, include_images=True)],
            runner.store,
        )[0]
    manifest_response = client.get(
        f"/api/attachments/{value['id']}/versions/1/representations/{representation}/manifest"
    )
    asset = manifest_response.json()["assets"][0]
    downloaded = client.get(asset["url"])
    assert downloaded.content == body
    assert hashlib.sha256(downloaded.content).hexdigest() == asset["sha256"] == digest
    assert downloaded.headers["content-type"] == CONVERTED_DOCX_MIME
    assert downloaded.headers["content-disposition"] == (
        'attachment; filename="converted-converted-docx.docx"'
    )
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.headers["content-security-policy"] == "sandbox"

    original_read = BlobStore.read_bytes

    def read_without_document_image(self, key, sha256, **kwargs):
        assert key != asset["storage_key"], "A DOCX must never be hydrated as image bytes"
        return original_read(self, key, sha256, **kwargs)

    monkeypatch.setattr(BlobStore, "read_bytes", read_without_document_image)
    request = {
        "messages": [{"role": "user", "content": "read selected images"}],
        "attachment_media": [{"source_id": "derived-document", "frozen_ref": frozen}],
        "effective_runtime": {"profile": {"vision": True}},
    }
    config = SimpleNamespace(adapter_id="native-media", adapter_version="3", protocol="responses")
    with pytest.raises(DomainError) as error:
        media_messages(request, database, settings, config)
    assert error.value.code == "attachment_image_unavailable"
    assert "base64" not in json.dumps(request)
    monkeypatch.setattr(jobs, "MAX_UPLOAD_BYTES", len(body) - 1)
    with pytest.raises(DomainError, match="大小上限"):
        runner._collect(output)

    for kind, mime in (
        (None, CONVERTED_DOCX_MIME),
        ("converted_document", "image/png"),
        ("converted_document", "application/pdf"),
    ):
        parsed["assets"][0].update(kind=kind, mime=mime)
        output.write_text(json.dumps(parsed), encoding="utf-8")
        with pytest.raises(DomainError, match="类型未获允许"):
            runner._collect(output)
