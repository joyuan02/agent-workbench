"""Exercise desktop attachment boundaries and verify a synthetic legacy migration."""

import os
import sqlite3
from contextlib import closing

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.test_channels import create_channel
from workbench.channels.credentials import CredentialVault
from workbench.channels.models import ChannelVersion
from workbench.config import PROJECT_ROOT, Settings
from workbench.db import Database
from workbench.desktop_import import import_profile, read_configured_model
from workbench.main import create_app

FOLDERS = "/api/desktop/folders"
TOKEN = "a" * 48
BRIDGE = "b" * 48


@pytest.fixture
def desktop(tmp_path, settings):
    profile = tmp_path / "profile"
    config = settings.model_copy(
        update={
            "desktop_port": 41999,
            "desktop_bridge_token": SecretStr(BRIDGE),
            "api_token": SecretStr(TOKEN),
            "database_url": f"sqlite:///{profile / 'workbench.db'}",
            "artifact_dir": profile / "artifacts",
            "credential_key_file": profile / "secrets" / "channel.key",
        }
    )
    with TestClient(
        create_app(config),
        base_url="http://127.0.0.1:41999",
        client=("127.0.0.1", 52001),
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as client:
        yield client


def project(client, title):
    response = client.post("/api/projects", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def task(client, project_id):
    response = client.post(
        "/api/conversations", json={"title": "附件任务", "project_id": project_id}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def grant(client, folder, project_id, *, recursive=False):
    response = client.post(
        FOLDERS,
        json={
            "project_id": project_id,
            "path": str(folder),
            "include_subdirectories": recursive,
        },
        headers={"X-MAC-Desktop-Bridge": BRIDGE},
    )
    assert response.status_code == 201, response.text
    assert str(folder) not in response.text
    return FOLDERS + "/" + response.json()["id"]


def entries(client, path):
    response = client.get(path + "/files")
    assert response.status_code == 200, response.text
    return {row["relative_path"]: row["id"] for row in response.json()["files"]}


def attach(client, path, conversation_id, *selected):
    return client.post(
        path + "/import",
        json={
            "conversation_id": conversation_id,
            "entries": selected,
        },
    )


def test_scope_and_versions(desktop, tmp_path):
    source = tmp_path / "校园"
    source.mkdir()
    source_file = source / "选题.md"
    source_file.write_text("version 1", encoding="utf-8")
    (source / "重复但独立.md").write_text("version 1", encoding="utf-8")
    (source / ".hidden.txt").write_text("ignore", encoding="utf-8")
    nested = source / "补充"
    nested.mkdir()
    (nested / "素材.txt").write_text("nested", encoding="utf-8")
    linked = source / "linked.txt"
    original = tmp_path / "outside.txt"
    original.write_text("outside", encoding="utf-8")
    os.link(original, linked)

    first_project = project(desktop, "校内项目")
    second_project = project(desktop, "别的项目")
    destination = task(desktop, first_project)
    other_destination = task(desktop, second_project)
    forbidden = desktop.post(FOLDERS, json={"project_id": first_project, "path": str(source)})
    assert forbidden.status_code == 403
    assert desktop.get(FOLDERS, params={"project_id": first_project}).json() == []
    folder = grant(desktop, source, first_project)
    listed = entries(desktop, folder)
    assert set(listed) == {"选题.md", "重复但独立.md"}
    assert attach(desktop, folder, other_destination, listed["选题.md"]).status_code == 403
    assert attach(desktop, folder, destination, "unknown").status_code == 409
    result = attach(desktop, folder, destination, *listed.values())
    assert result.status_code == 201, result.text
    snapshots = {item["name"]: item for item in result.json()}
    first = snapshots["选题.md"]
    duplicate = snapshots["重复但独立.md"]
    assert first["id"] != snapshots["重复但独立.md"]["id"]
    assert first["version"] == 1
    assert not duplicate["referenced"]
    removal = desktop.post(
        f"/api/attachments/{duplicate['id']}/removal",
        json={"action": "delete", "expected_revision": duplicate["revision"]},
    )
    assert removal.status_code == 200, removal.text
    reused = attach(desktop, folder, destination, listed["选题.md"]).json()[0]
    assert reused["version_id"] == first["version_id"]
    assert reused["reused"]

    source_file.write_text("version 2 with changed size", encoding="utf-8")
    assert attach(desktop, folder, destination, listed["选题.md"]).status_code == 409
    assert grant(desktop, source, first_project, recursive=True) == folder
    assert attach(desktop, folder, destination, listed["重复但独立.md"]).status_code == 409
    listed = entries(desktop, folder)
    assert "补充/素材.txt" in listed
    revised = attach(desktop, folder, destination, listed["选题.md"]).json()[0]
    assert revised["id"] == first["id"]
    assert revised["version"] == 2
    assert revised["sha256"] != first["sha256"]

    assert desktop.delete(folder).status_code == 204
    assert attach(desktop, folder, destination, listed["选题.md"]).status_code == 404
    assert (
        desktop.get(f"/api/attachments/{first['id']}/versions/1/original").content == b"version 1"
    )


def test_web_has_no_desktop_picker(client):
    assert client.get(FOLDERS, params={"project_id": "anything"}).status_code == 404


def test_profile_copy_preserves_snapshot_and_encrypted_connections(tmp_path, settings, monkeypatch):
    legacy = tmp_path / "legacy"
    data = legacy / "data"
    data.mkdir(parents=True)
    (legacy / ".env").write_text(
        "WORKBENCH_MODEL_NAME=legacy-default\n"
        "WORKBENCH_MODEL_BASE_URL=https://example.test/v1\n"
        "WORKBENCH_MODEL_API_KEY=synthetic-default-key\n"
        'WORKBENCH_EXTENSION_MODULES=["example_not_imported"]\n',
        encoding="utf-8",
    )
    config = settings.model_copy(
        update={
            "database_url": f"sqlite:///{data / 'workbench.db'}",
            "artifact_dir": data / "artifacts",
            "credential_key_file": data / "secrets" / "channel.key",
        }
    )
    target = tmp_path / "new-desktop"
    with TestClient(create_app(config)) as client:
        channel = create_channel(client)
        conversation_id = task(client, project(client, "历史"))
        uploaded = client.post(
            f"/api/conversations/{conversation_id}/attachments",
            files={"file": ("history.txt", b"original document", "text/plain")},
        )
        assert uploaded.status_code == 201, uploaded.text
        imported = uploaded.json()
        import_profile(legacy, target)
        with pytest.raises(ValueError, match="尚未创建"):
            import_profile(legacy, target)
        with monkeypatch.context() as patch:

            def bad_schema(_database):
                raise RuntimeError("cannot migrate staged schema")

            patch.setattr(Database, "migrate", bad_schema)
            failed_schema = tmp_path / "failed-schema"
            with pytest.raises(ValueError, match="无法将旧版数据库升级"):
                import_profile(legacy, failed_schema)
            assert not failed_schema.exists()
        legacy_blob = config.resolved_attachment_dir() / (imported["sha256"] + ".blob")
        legacy_blob.write_bytes(b"corrupted data")
        failed = tmp_path / "failed-copy"
        with pytest.raises(ValueError, match="内容校验"):
            import_profile(legacy, failed)
        assert not failed.exists()
        legacy_blob.write_bytes(b"original document")

    # A clean legacy shutdown often removes WAL/SHM sidecars. Importing the
    # closed profile must not recreate them, even though it retains WAL mode.
    migrations = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    migrations.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    original_database = Database(config.resolved_database_url())
    try:
        with original_database.engine.connect() as original:
            original.exec_driver_sql("PRAGMA foreign_keys=OFF")
            original.commit()
            with original.begin():
                migrations.attributes["connection"] = original
                command.downgrade(migrations, "0024a20261114")
                assert original.exec_driver_sql("PRAGMA foreign_key_check").first() is None
    finally:
        original_database.close()
    before = {item.name: item.stat().st_mtime_ns for item in data.glob("workbench.db*")}
    stopped_copy = tmp_path / "copy-of-stopped-profile"
    import_profile(legacy, stopped_copy)
    after = {item.name: item.stat().st_mtime_ns for item in data.glob("workbench.db*")}
    assert after == before
    with closing(sqlite3.connect(stopped_copy / "workbench.db")) as upgraded:
        assert upgraded.execute("SELECT COUNT(*) FROM desktop_folders").fetchone()[0] == 0
    restored = config.model_copy(
        update={
            "database_url": f"sqlite:///{target / 'workbench.db'}",
            "credential_key_file": target / "secrets" / "channel.key",
            "artifact_dir": target / "artifacts",
        }
    )
    model_settings = read_configured_model(target)
    assert len(model_settings) == 3
    for name, value in model_settings.items():
        monkeypatch.setenv(name, value)
    effective = Settings(_env_file=None)
    assert effective.live_ready and effective.model_name == "legacy-default"
    assert effective.model_base_url == "https://example.test/v1"
    assert effective.model_api_key.get_secret_value() == "synthetic-default-key"
    assert not (target / ".env").exists()
    assert (
        b"synthetic-default-key" not in (target / "secrets" / "configured-model.enc").read_bytes()
    )
    copy_db = Database(restored.resolved_database_url())
    try:
        with copy_db.transaction() as session:
            version = session.get(ChannelVersion, channel["version_id"])
            assert (
                version
                and CredentialVault(restored).decrypt(channel["id"], version.encrypted_api_key)
                == "test-channel-key"
            )
    finally:
        copy_db.close()
    assert (restored.resolved_attachment_dir() / (imported["sha256"] + ".blob")).read_bytes() == (
        b"original document"
    )
    with closing(sqlite3.connect(data / "workbench.db")) as original:
        assert original.execute("SELECT COUNT(*) FROM channel_versions").fetchone()[0] == 1
