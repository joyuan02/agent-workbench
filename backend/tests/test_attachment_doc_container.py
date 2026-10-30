"""No live Docker engine is used in these converter protocol tests."""

import io
import os
import zipfile

from workbench.attachments.parsers import parse_file


def configured_cli(monkeypatch, tmp_path):
    cli = tmp_path / ("docker.exe" if os.name == "nt" else "docker")
    cli.touch()
    cli.chmod(0o700)
    monkeypatch.setenv("MAC_ATTACHMENT_DOCKER_CLI", str(cli))
    monkeypatch.setattr("shutil.which", lambda _name: None)
    return str(cli)


def test_doc_requires_configured_container_and_never_uses_host_office(monkeypatch, tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"fixture")
    monkeypatch.delenv("MAC_ATTACHMENT_DOC_IMAGE", raising=False)
    monkeypatch.setattr(
        "subprocess.Popen", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("host command"))
    )
    result = parse_file(source, source.name)
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "legacy_doc_converter_unavailable"


def test_doc_rejects_floating_image_before_launch(monkeypatch, tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    monkeypatch.setenv("MAC_ATTACHMENT_DOC_IMAGE", "example/converter:latest")
    configured_cli(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "subprocess.Popen",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not launch")),
    )
    result = parse_file(source, source.name)
    assert result["error"]["code"] == "legacy_doc_image_unpinned"


def test_doc_converter_has_one_readonly_mount_and_pinned_local_daemon(monkeypatch, tmp_path):
    source = tmp_path / "old.doc"
    source.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"fixture")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("word/document.xml", "<document>converted</document>")
    launches, cleanups = [], []

    class FakeProcess:
        def __init__(self, argv, **kwargs):
            launches.append(argv)
            self.stdout = io.BytesIO(output.getvalue())

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setenv("MAC_ATTACHMENT_DOC_IMAGE", "sha256:" + "a" * 64)
    monkeypatch.setenv("MAC_ATTACHMENT_DOC_CONTAINER_NAME", "mac-doc-test-lease-1")
    cli = configured_cli(monkeypatch, tmp_path)
    monkeypatch.setattr("subprocess.Popen", FakeProcess)
    monkeypatch.setattr("subprocess.run", lambda argv, **_kwargs: cleanups.append(argv))

    def native(ctx):
        assert ctx.path.name == "converted.docx"
        ctx.segment("paragraph", "converted", {"paragraph": 1})

    monkeypatch.setattr("workbench.attachments.parser_office.parse_docx", native)
    result = parse_file(source, source.name)
    assert result["status"] == "ready" and result["format"] == "doc"
    assert result["segments"][0]["text"] == "converted"
    retained = next(
        asset for asset in result["assets"] if asset.get("kind") == "converted_document"
    )
    assert (
        tmp_path / "parsed-assets" / retained["path"].split("/")[-1]
    ).read_bytes() == output.getvalue()
    assert result["parser"]["conversion"]["converted_sha256"] == retained["sha256"]
    argv = launches[0]
    assert argv[0] == cleanups[0][0] == cli
    assert argv[argv.index("--network") + 1] == "none"
    assert argv[argv.index("--log-driver") + 1] == "none"
    assert argv[argv.index("--pull") + 1] == "never" and "--read-only" in argv
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    assert argv[argv.index("--user") + 1] == "10001:10001"
    assert len([part for part in argv if part == "--mount"]) == 1
    assert argv[argv.index("--mount") + 1].endswith("target=/input,readonly")
    assert "--host" in argv and "--config" in argv
    assert "docker.sock" not in argv[argv.index("--mount") + 1]
    assert cleanups[0][-3:] == ["rm", "--force", "mac-doc-test-lease-1"]
