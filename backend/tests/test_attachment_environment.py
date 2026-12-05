"""Readiness failures remain local, fixed-message diagnostics."""

import json
from types import SimpleNamespace

from workbench.attachments import environment


def test_readiness_is_cached_and_never_returns_process_output(settings, monkeypatch):
    environment._cache.clear()
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        return SimpleNamespace(
            returncode=0, stdout=json.dumps({"ocr": True, "pdf": True, "office": True}).encode()
        )

    monkeypatch.setattr(environment.subprocess, "run", run)
    monkeypatch.setattr(environment, "resolve_docker_cli", lambda _: None)
    first = environment.inspect_environment(settings)
    second = environment.inspect_environment(settings)
    assert first == second and len(commands) == 1
    assert {row["id"] for row in first["checks"] if row["ready"]} == {
        "text",
        "office",
        "ocr",
        "pdf",
    }
    assert "token" not in json.dumps(first)


def test_unavailable_parser_and_docker_do_not_block_text(settings, monkeypatch):
    environment._cache.clear()

    def failed(*_args, **_kwargs):
        raise OSError("PRIVATE-SOURCE-PATH-AND-CREDENTIAL")

    monkeypatch.setattr(environment.subprocess, "run", failed)
    monkeypatch.setattr(environment, "resolve_docker_cli", lambda _: None)
    report = environment.inspect_environment(settings)
    assert [row["id"] for row in report["checks"] if row["ready"]] == ["text"]
    assert "PRIVATE" not in json.dumps(report)


def test_docker_probe_only_inspects_fixed_local_image(settings, monkeypatch):
    environment._cache.clear()
    settings.attachment_doc_image = "sha256:" + "a" * 64
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        return SimpleNamespace(returncode=0, stdout=b"linux\n" if "inspect" in argv else b"{}")

    monkeypatch.setattr(environment.subprocess, "run", run)
    monkeypatch.setattr(environment, "resolve_docker_cli", lambda _: "trusted-docker")
    report = environment.inspect_environment(settings)
    assert next(row["ready"] for row in report["checks"] if row["id"] == "doc")
    assert "--host" in commands[1] and "--config" in commands[1]
    assert "run" not in commands[1] and "pull" not in commands[1]


def test_native_pdf_does_not_require_docker_or_announce_ocr(settings, monkeypatch):
    environment._cache.clear()
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        return SimpleNamespace(returncode=0, stdout=b'{"pdf_native":true}')

    monkeypatch.setattr(environment.subprocess, "run", run)
    monkeypatch.setattr(environment, "resolve_docker_cli", lambda _: "installed-docker")
    checks = {row["id"]: row for row in environment.inspect_environment(settings)["checks"]}
    assert checks["pdf"]["ready"] and checks["pdf"]["label"] == "PDF 文字与预览"
    assert not checks["ocr"]["ready"] and not checks["doc"]["ready"]
    assert len(commands) == 1


def test_health_route_projects_only_readiness(client, monkeypatch):
    monkeypatch.setattr(
        environment,
        "inspect_environment",
        lambda *_args, **_kwargs: {"checks": [{"id": "text", "ready": True}]},
    )
    response = client.get("/api/attachment-environment")
    assert response.status_code == 200 and response.json()["checks"][0]["ready"]
