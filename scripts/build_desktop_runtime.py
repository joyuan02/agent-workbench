"""Stage a pinned, relocatable Windows x64 runtime for the desktop installer."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "desktop" / "src-tauri" / "runtime"
WHEEL_LOCK = ROOT / "scripts" / "desktop-requirements-win-x64.lock"
PYTHON = "3.14.10"
PYTHON_ABI = "314"
PYTHON_ARCHIVE = f"python-{PYTHON}-embed-amd64.zip"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON}/{PYTHON_ARCHIVE}"
PYTHON_SHA256 = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
MANIFEST = "mac-desktop-runtime.json"


def verify_python(archive: Path) -> None:
    with archive.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    if checksum != PYTHON_SHA256:
        raise ValueError(f"Python archive does not match the pinned SHA-256: {archive.name}")


def install_python(stage: Path, archive: Path, wheelhouse: Path | None) -> None:
    verify_python(archive)
    python_dir = stage / "python"
    with ZipFile(archive) as bundle:
        bundle.extractall(python_dir)
    (python_dir / f"python{PYTHON_ABI}._pth").write_text(
        f"python{PYTHON_ABI}.zip\n.\nLib/site-packages\n../backend\n", encoding="ascii"
    )
    site = python_dir / "Lib" / "site-packages"
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "pip",
        "--isolated",
        "install",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--require-hashes",
        "--no-deps",
        "--no-compile",
        "--python-version",
        PYTHON,
        "--implementation",
        "cp",
        "--platform",
        "win_amd64",
        "--abi",
        f"cp{PYTHON_ABI}",
        "--target",
        str(site),
        "--requirement",
        str(WHEEL_LOCK),
    ]
    if wheelhouse is not None:
        command += ["--no-index", "--find-links", str(wheelhouse)]
    subprocess.run(command, check=True)
    # Pip generates executables that point at the builder's Python. The
    # desktop starts the runtime itself and does not ship these entry points.
    launchers = site / "bin"
    if launchers.is_dir():
        for launcher in launchers.iterdir():
            launcher.unlink()
        launchers.rmdir()
        for record in site.glob("*.dist-info/RECORD"):
            contents = record.read_text(encoding="utf-8")
            retained = [line for line in contents.splitlines() if not line.startswith("../../bin/")]
            if len(retained) < len(contents.splitlines()):
                record.write_text("\n".join(retained) + "\n", encoding="utf-8", newline="\n")


def copy_from_source(relative: Path, stage: Path) -> None:
    source = ROOT / relative
    if not source.is_file() or source.resolve() != source:
        raise ValueError(f"Missing or linked runtime resource: {relative}")
    destination = stage / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def collect_application(stage: Path) -> None:
    required = (
        "backend/alembic.ini",
        "docs/attachment-parser/models.lock.json",
        "frontend/dist/index.html",
        "scripts/desktop_runtime.py",
    )
    for name in required:
        copy_from_source(Path(name), stage)
    trees = (
        ("backend/workbench", {".py"}),
        ("backend/migrations", {".py", ".mako"}),
        ("platform_skills", {".md"}),
        (
            "frontend/dist/assets",
            {".js", ".css", ".ico", ".png", ".svg", ".webp", ".woff", ".woff2"},
        ),
    )
    for directory, suffixes in trees:
        source_dir = ROOT / directory
        if not source_dir.is_dir() or source_dir.resolve() != source_dir:
            raise ValueError(f"Missing or linked runtime resource directory: {directory}")
        for source in sorted(source_dir.rglob("*")):
            if source.suffix.lower() in suffixes and source.is_file():
                copy_from_source(source.relative_to(ROOT), stage)


def verify_application(stage: Path) -> None:
    subprocess.run(
        [
            str(stage / "python" / "python.exe"),
            "-I",
            "-B",
            "-c",
            "import aiosignal, aiohttp, alembic, docx, fastapi, httpx, lxml.etree, "
            "openpyxl, PIL.Image, pptx, pypdfium2, qqbot_agent_sdk, sqlite3, sqlalchemy, ssl, uvicorn; "
            "from cryptography.fernet import Fernet; "
            "from workbench.attachments.parsers import parse_file",
        ],
        cwd=stage,
        check=True,
        timeout=30,
    )


def publish(stage: Path, output: Path, temporary: Path) -> None:
    previous = temporary / "previous-runtime"
    if output.exists():
        output.rename(previous)
    try:
        stage.rename(output)
    except OSError:
        if previous.exists():
            previous.rename(output)
        raise


def build(output: Path, archive: Path | None, wheelhouse: Path | None, replace: bool) -> None:
    if output.is_symlink() or output.is_junction():
        raise ValueError("The desktop runtime output must be a regular directory")
    output = output.resolve()
    if output.exists() and (not replace or not (output / MANIFEST).is_file()):
        raise FileExistsError(
            f"Use a new output directory or --replace a generated runtime: {output}"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".mac-runtime-", dir=output.parent) as work:
        temporary = Path(work)
        stage = temporary / "runtime"
        stage.mkdir()
        collect_application(stage)
        if archive is None:
            archive = temporary / PYTHON_ARCHIVE
            with urlopen(PYTHON_URL, timeout=60) as response, archive.open("wb") as target:
                shutil.copyfileobj(response, target)
        install_python(stage, archive, wheelhouse)
        verify_application(stage)
        (stage / MANIFEST).write_text(
            json.dumps({"platform": "win-amd64", "python": PYTHON, "sha256": PYTHON_SHA256}) + "\n",
            encoding="ascii",
        )
        publish(stage, output, temporary)
    print(f"Desktop runtime ready at {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--python-archive", type=Path, help="use the pinned embeddable ZIP offline")
    parser.add_argument(
        "--wheelhouse", type=Path, help="install only from this local wheel directory"
    )
    parser.add_argument(
        "--replace", action="store_true", help="replace a previously generated runtime"
    )
    arguments = parser.parse_args()
    if os.name != "nt":
        parser.error("The runtime must be built and verified on Windows")
    build(arguments.output, arguments.python_archive, arguments.wheelhouse, arguments.replace)


if __name__ == "__main__":
    main()
