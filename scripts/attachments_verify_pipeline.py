"""Run owned fixtures through upload, the real parser process, CAS and freeze.

Always creates isolated application data and uses no business model execution.
"""

import argparse
import asyncio
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


async def verify(args):
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from workbench.attachments.context import bind_context
    from workbench.attachments.jobs import AttachmentJobRunner
    from workbench.config import Settings
    from workbench.conversations.models import ConversationExecution
    from workbench.db import Database
    from workbench.framework.context_policy import ContextPolicy
    from workbench.main import create_app
    from workbench.runtime.artifacts import ArtifactStore
    from workbench.runtime.models import IssueRun

    output = args.output.resolve()
    if output.exists() or not args.samples.is_dir() or not args.python.is_file():
        raise RuntimeError(
            "Require fixture directory, parser executable and a new output directory"
        )
    output.mkdir(parents=True)
    settings = Settings(
        _env_file=None,
        database_url="sqlite:///" + str(output / "check.db"),
        artifact_dir=output / "artifacts",
        credential_key_file=output / "key",
        model_name="",
        attachment_parser_python=args.python.resolve(),
        attachment_model_dir=args.models.resolve(),
        attachment_timeout_seconds=180,
    )
    database = Database(settings.resolved_database_url())
    runner = AttachmentJobRunner(database, settings)
    rows = []
    try:
        with TestClient(create_app(settings, database, seed=True)) as client:
            agent = client.get("/api/agents").json()[0]
            conversation = client.post(
                "/api/conversations",
                json={
                    "kind": "private",
                    "title": "Owned fixture pipeline",
                    "members": [{"agent_version_id": agent["version_id"], "alias": "Reader"}],
                },
            ).json()
            for path in sorted(args.samples.glob("*")):
                if not path.is_file() or path.suffix.lower() not in {
                    ".md",
                    ".png",
                    ".docx",
                    ".xlsx",
                    ".pptx",
                    ".pdf",
                    ".zip",
                }:
                    continue
                original = path.read_bytes()
                response = client.post(
                    f"/api/conversations/{conversation['id']}/attachments",
                    files={"file": (path.name, original, "application/octet-stream")},
                )
                assert response.status_code == 201, response.text
                item = response.json()
                for _ in range(4000):
                    await runner.tick()
                    item = client.get(f"/api/attachments/{item['id']}/versions/1").json()
                    if item["status"] not in {"queued", "running", "pending"}:
                        break
                    await asyncio.sleep(0.05)
                if path.suffix == ".zip" and item["status"] == "needs_selection":
                    with zipfile.ZipFile(path) as archive:
                        members = [
                            entry.filename
                            for entry in archive.infolist()
                            if not entry.is_dir()
                            and Path(entry.filename).suffix.lower() in {".md", ".txt"}
                        ][:1]
                    assert members
                    action = client.post(
                        f"/api/attachment-jobs/{item['job']['id']}/actions",
                        json={
                            "action": "retry",
                            "expected_revision": item["job"]["revision"],
                            "options": {"zip_members": members},
                        },
                    )
                    assert action.status_code == 200, action.text
                    for _ in range(4000):
                        await runner.tick()
                        item = client.get(f"/api/attachments/{item['id']}/versions/1").json()
                        if item["status"] not in {"queued", "running", "pending"}:
                            break
                        await asyncio.sleep(0.05)
                assert item["status"] in {"ready", "partial"}, item
                representation = item["representation"]["id"]
                base = f"/api/attachments/{item['id']}/versions/1"
                assert client.get(base + "/original").content == original
                manifest = client.get(
                    base + "/representations/" + representation + "/manifest"
                ).json()
                for asset in manifest.get("assets", []):
                    payload = client.get(
                        base + "/representations/" + representation + "/assets/" + asset["asset_id"]
                    )
                    assert (
                        payload.status_code == 200
                        and hashlib.sha256(payload.content).hexdigest() == asset["sha256"]
                    )
                sent = client.post(
                    f"/api/conversations/{conversation['id']}/messages",
                    json={
                        "content": "Record owned fixture " + path.name,
                        "execute": False,
                        "attachment_refs": [
                            {
                                "attachment_id": item["id"],
                                "version_id": item["version_id"],
                                "representation_id": representation,
                            }
                        ],
                    },
                    headers={"Idempotency-Key": "owned-" + path.name},
                )
                assert sent.status_code == 202, sent.text
                with database.transaction() as session:
                    refs = session.get(ConversationExecution, sent.json()["id"]).inputs[
                        "attachment_refs"
                    ]
                    sources, documents, media = bind_context(
                        session,
                        ArtifactStore(settings.resolved_artifact_dir()),
                        refs,
                        ContextPolicy(),
                    )
                    assert len(sources) == len(documents) == 1 and not media
                rows.append(
                    {
                        "file": path.name,
                        "status": item["status"],
                        "original_bytes_verified": True,
                        "asset_hashes_verified": len(manifest.get("assets", [])),
                        "frozen_context_verified": True,
                        "segments": len(manifest.get("segments", [])),
                        "coverage": manifest.get("coverage", {}),
                    }
                )
                (output / "pipeline.json").write_text(
                    json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(path.name + ": " + item["status"], flush=True)
            with database.transaction() as session:
                assert session.scalar(select(func.count()).select_from(IssueRun)) == 0
    finally:
        await runner.close()
        database.close()
    print("Verified " + str(len(rows)) + " owned fixtures; business model runs=0", flush=True)


def main():
    parser = argparse.ArgumentParser()
    for name in ("samples", "python", "models", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    asyncio.run(verify(parser.parse_args()))


if __name__ == "__main__":
    main()
