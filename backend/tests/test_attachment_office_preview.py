from pathlib import Path
from types import SimpleNamespace

import pytest

from workbench.attachments import parser_render


@pytest.mark.parametrize("suffix", ["doc", "docx", "xlsx", "pptx"])
def test_stored_blob_uses_validated_upload_format_for_office_pages(tmp_path, monkeypatch, suffix):
    original = tmp_path / "immutable.blob"
    original.write_bytes(b"OWNED_SOURCE_BYTES")
    warnings, calls = [], []
    monkeypatch.setenv("MAC_ATTACHMENT_OFFICE_IMAGE", "sha256:" + "a" * 64)
    monkeypatch.setattr(parser_render, "resolve_docker_cli", lambda *_: "/owned/docker")

    def spawn(argv, **_kwargs):
        mount = argv[argv.index("--mount") + 1]
        folder = Path(mount.split("source=", 1)[1].split(",target=", 1)[0])
        assert (folder / ("source." + suffix)).read_bytes() == original.read_bytes()
        assert argv[-1] == suffix
        calls.append(argv)
        raise OSError("Owned test stops before launching any external process")

    monkeypatch.setattr(parser_render.subprocess, "Popen", spawn)
    context = SimpleNamespace(
        path=original,
        filename="uploaded." + suffix,
        asset_dir=tmp_path / "assets",
        warn=lambda code, *_args: warnings.append(code),
    )
    parser_render.render_office(context)
    assert len(calls) == 1 and warnings == ["office_preview_failed"]
