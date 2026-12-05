import json
import os
import secrets
import sqlite3
import subprocess
import time
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Thread

import httpx
import pytest
from scripts.desktop_runtime import ATTACHMENT_FILE, read_attachment_settings

RUNTIME = os.environ.get("MAC_TEST_DESKTOP_RUNTIME")


@pytest.mark.skipif(not RUNTIME, reason="set MAC_TEST_DESKTOP_RUNTIME for packaged loopback tests")
@pytest.mark.parametrize("shutdown", ["command", "eof"])
def test_desktop_listener_migrates_starts_worker_and_stops(tmp_path, shutdown):
    runtime = Path(RUNTIME).resolve()
    executable = runtime / "python" / "python.exe"
    token = secrets.token_hex(32)
    profile = tmp_path / "桌面 资料"
    command = [
        str(executable),
        "-u",
        str(runtime / "scripts/desktop_runtime.py"),
        "--data-dir",
        str(profile),
    ]
    environment = os.environ | {
        "WORKBENCH_DESKTOP_TOKEN": token,
        "WORKBENCH_DESKTOP_BRIDGE_TOKEN": secrets.token_hex(32),
        "WORKBENCH_EXTENSION_MODULES": '["do_not_load_host_extension"]',
        "WORKBENCH_DATABASE_URL": "not_the_desktop_database",
    }
    with (
        (tmp_path / "desktop.log").open("w+b") as log,
        subprocess.Popen(
            command,
            cwd=tmp_path,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            encoding="utf-8",
        ) as process,
    ):
        assert process.stdout is not None and process.stdin is not None
        lines = Queue()
        Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
        try:
            line = lines.get(timeout=30)
            if not line:
                log.seek(0)
                pytest.fail(log.read().decode("utf-8", errors="replace"))
            ready = json.loads(line)
            assert ready["event"] == "ready"
            assert 0 < ready["port"] <= 65535
            connection = HTTPConnection("127.0.0.1", ready["port"], timeout=5)
            try:
                connection.request("GET", "/api/health")
                denied = connection.getresponse()
                assert denied.status == 401
                denied.read()
                connection.request(
                    "GET", "/api/health", headers={"Authorization": f"Bearer {token}"}
                )
                response = connection.getresponse()
                assert response.status == 200
                assert json.loads(response.read())["active_workers"] == 1
            finally:
                connection.close()
            if shutdown == "command":
                assert_pdf_attachment(ready["port"], token)
                process.stdin.write("shutdown\n")
                process.stdin.flush()
            else:
                process.stdin.close()
            assert process.wait(timeout=12) == 0
        finally:
            if process.poll() is None:
                process.kill()

    with sqlite3.connect(profile / "workbench.db") as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()
        assert db.execute("SELECT count(*) FROM worker_heartbeats").fetchone() == (0,)


def test_advanced_attachment_settings_are_optional_and_accept_local_paths(tmp_path):
    assert read_attachment_settings(tmp_path) == {}
    models = tmp_path / "离线 模型"
    models.mkdir()
    (tmp_path / ATTACHMENT_FILE).write_text(
        json.dumps(
            {"attachment_model_dir": str(models), "attachment_doc_image": "sha256:" + "a" * 64}
        ),
        encoding="utf-8",
    )
    assert read_attachment_settings(tmp_path) == {
        "WORKBENCH_ATTACHMENT_MODEL_DIR": str(models.resolve()),
        "WORKBENCH_ATTACHMENT_DOC_IMAGE": "sha256:" + "a" * 64,
    }


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"extension_modules": ["unexpected"]}, "unsupported settings"),
        ({"attachment_parser_python": []}, "non-empty string"),
        ({"attachment_docker_cli": "docker.exe"}, "absolute local path"),
        ({"attachment_office_image": "mac/office:latest"}, "pinned SHA-256 digest"),
        ({"attachment_model_dir": ""}, "non-empty string"),
    ],
)
def test_advanced_attachment_settings_reject_invalid_entries(tmp_path, settings, message):
    (tmp_path / ATTACHMENT_FILE).write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        read_attachment_settings(tmp_path)


def pdf_fixture():
    text = b"BT /F1 18 Tf 10 55 Td (MAC PDF fixture) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 210 110] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream",
    ]
    content = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, object_bytes in enumerate(objects, start=1):
        offsets.append(len(content))
        content.extend(b"%d 0 obj\n%s\nendobj\n" % (index, object_bytes))
    start = len(content)
    content.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        content.extend(b"%010d 00000 n \n" % offset)
    content.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start)
    return bytes(content)


def assert_pdf_attachment(port, token):
    content = pdf_fixture()
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
        timeout=5,
    ) as client:
        conversation = client.post("/api/conversations", json={"title": "PDF smoke fixture"})
        assert conversation.status_code == 201, conversation.text
        uploaded = client.post(
            f"/api/conversations/{conversation.json()['id']}/attachments",
            files={"file": ("fixture.pdf", content, "application/pdf")},
            headers={"Idempotency-Key": "synthetic-pdf"},
        )
        assert uploaded.status_code == 201, uploaded.text
        endpoint = f"/api/attachments/{uploaded.json()['id']}/versions/1"
        deadline = time.monotonic() + 12
        while True:
            status = client.get(endpoint).raise_for_status().json()
            if status["status"] not in {"queued", "running"} or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        assert status["status"] == "partial", status
        representation = status["representation"]
        assert representation["coverage"]["text"] == "native_only"
        assert representation["page_count"] == 1
        manifest = client.get(f"{endpoint}/representations/{representation['id']}/manifest")
        assert manifest.status_code == 200, manifest.text
        assert manifest.json()["assets"][0]["mime"] == "image/png"
        assert client.get(f"{endpoint}/original").content == content


@pytest.mark.skipif(not RUNTIME, reason="set MAC_TEST_DESKTOP_RUNTIME for packaged parser tests")
def test_packaged_pdf_parser_reads_searchable_text_and_preview_without_models(tmp_path):
    runtime = Path(RUNTIME).resolve()
    executable = runtime / "python" / "python.exe"
    content = pdf_fixture()
    original = tmp_path / "fixture.pdf"
    original.write_bytes(content)
    output = tmp_path / "result" / "output.json"
    parsed = subprocess.run(
        [
            str(executable),
            "-I",
            "-B",
            "-m",
            "workbench.attachments.parser_cli",
            "--input",
            str(original),
            "--filename",
            original.name,
            "--output",
            str(output),
        ],
        env=os.environ | {"MAC_ATTACHMENT_MODEL_DIR": str(tmp_path / "no-models")},
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
    )
    assert parsed.returncode == 0, parsed.stderr.decode("utf-8", errors="replace")
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["status"] == "partial"
    assert report["page_count"] == 1
    assert report["coverage"]["text"] == "native_only"
    assert report["parser"]["pdf_backend"] == "pypdfium2-native"
    assert report["segments"][0]["text"] == "MAC PDF fixture"
    assert report["segments"][0]["locator"]["page"] == 1
    assert report["assets"][0]["mime"] == "image/png"
    assert (output.parent / report["assets"][0]["path"]).is_file()
    assert original.read_bytes() == content
