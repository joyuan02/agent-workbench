"""Create a reviewable source archive without dependencies, credentials, or runtime data."""

import argparse
import hashlib
import json
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRECTORIES = {
    ".venv",
    "node_modules",
    ".runtime",
    "data",
    "build",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "playwright-report",
}


def source_files(directory):
    for entry in sorted(directory.iterdir(), key=lambda item: item.name):
        if entry.is_symlink():
            continue
        if entry.is_dir():
            if entry.name not in EXCLUDED_DIRECTORIES and not entry.name.endswith(".egg-info"):
                yield from source_files(entry)
        elif (
            (not entry.name.startswith(".env") or entry.name == ".env.example")
            and entry.name != "SOURCE_MANIFEST.json"
            and entry.suffix not in {".pyc", ".log", ".db", ".sqlite", ".tsbuildinfo", ".zip"}
        ):
            yield entry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT.parent / "Agent_Workbench_v0_3.zip")
    output = parser.parse_args().output.resolve()
    files = list(source_files(ROOT))
    records = []
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for file in files:
            relative = file.relative_to(ROOT).as_posix()
            content = file.read_bytes()
            archive.writestr("agent-workbench/" + relative, content)
            records.append(
                {
                    "path": relative,
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )
        archive.writestr(
            "agent-workbench/SOURCE_MANIFEST.json",
            json.dumps(
                {
                    "version": tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
                        "project"
                    ]["version"],
                    "files": records,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert {
            "agent-workbench/README.md",
            "agent-workbench/requirements.lock",
            "agent-workbench/frontend/dist/index.html",
            "agent-workbench/backend/workbench/worker.py",
        } <= names
    print(
        json.dumps({"output": str(output), "files": len(records), "bytes": output.stat().st_size})
    )


if __name__ == "__main__":
    main()
