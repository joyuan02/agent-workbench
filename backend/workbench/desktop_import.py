"""Copy a legacy MAC profile into a new desktop profile before startup."""

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from dotenv import dotenv_values
from sqlalchemy.engine import URL

from workbench.config import PROJECT_ROOT, Settings
from workbench.db import Database
from workbench.desktop_files import is_link

MARKDOWN_STORES = (
    "artifacts",
    "delivery_drafts",
    "conversation_materials",
    "web_sources",
    "capability_operations",
)
BLOB_KEY = re.compile(r"[a-f0-9]{64}\.blob")
MD_KEY = re.compile(r"[a-f0-9]{64}\.md")
CREDENTIALS = (
    ("channel_versions", "channel_id", "encrypted_api_key", ""),
    ("service_connections", "id", "encrypted_credential", "service:"),
    ("qq_bots", "app_id", "encrypted_secret", "qq:"),
)
MODEL_SETTINGS = {
    "WORKBENCH_MODEL_BASE_URL",
    "WORKBENCH_MODEL_NAME",
    "WORKBENCH_MODEL_API_KEY",
}
MODEL_RECORD_TYPE = "mac.desktop.configured-model.v1"
logger = logging.getLogger(__name__)


def _checked(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if is_link(info) or not expected(info.st_mode) or path.resolve(strict=True) != path:
        raise ValueError("旧版数据包含无法安全读取的路径")
    return path


def _find_source(source):
    source = source.absolute()
    _checked(source, directory=True)
    if (source / "workbench.db").exists():
        return source, source.parent if source.name.lower() == "data" else source
    data = source / "data"
    if (data / "workbench.db").exists():
        return _checked(data, directory=True), source
    raise ValueError("目录中找不到旧版 MAC 的 workbench.db")


def _database_files(database):
    files = {}
    for suffix in ("", "-wal", "-journal"):
        path = database.with_name(database.name + suffix)
        try:
            info = _checked(path).lstat()
        except FileNotFoundError:
            if suffix:
                continue
            raise
        files[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return files


def _backup(source, target):
    database = _checked(source / "workbench.db")
    # Opening a read-only WAL-mode SQLite database can still create sidecars.
    # Let SQLite recover and produce the logical backup only in a private copy.
    with TemporaryDirectory(prefix=".sqlite-source-", dir=target.parent.parent) as staging:
        staging = Path(staging)
        files = _database_files(database)
        for path in files:
            shutil.copyfile(path, staging / path.name)
        if _database_files(database) != files:
            raise ValueError("复制期间旧版数据库有变化，请先关闭旧版 MAC 再重试")
        deadline = time.monotonic() + 30

        def progress(_status, _remaining, _total):
            if time.monotonic() >= deadline:
                raise ValueError("无法及时复制旧版数据库，请先关闭旧版 MAC 再重试")

        with (
            closing(sqlite3.connect(staging / database.name, timeout=5)) as old,
            closing(sqlite3.connect(target)) as copy,
        ):
            old.backup(copy, pages=256, progress=progress)
            copy.execute("PRAGMA journal_mode=DELETE")
            copy.execute("PRAGMA secure_delete=ON")
            if (
                copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or copy.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("旧版数据库未通过完整性检查")
            tables = {
                row[0] for row in copy.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            if not {"alembic_version", "agents", "conversations"}.issubset(tables):
                raise ValueError("所选数据库不属于此版本的 MAC 平台")
            revisions = copy.execute("SELECT version_num FROM alembic_version").fetchall()
            known = {
                path.name.split("_", 1)[0]
                for path in (PROJECT_ROOT / "backend" / "migrations" / "versions").glob("*.py")
            }
            if len(revisions) != 1 or revisions[0][0] not in known:
                raise ValueError("旧版数据库的版本不受支持")
            # Permissions are grants to specific scopes on the source computer.
            for table in (
                "attachment_desktop_file_bindings",
                "desktop_folders",
                "worker_heartbeats",
            ):
                if table in tables:
                    copy.execute(f"DELETE FROM {table}")
            copy.commit()
            return tables


def _write_private(destination, content):
    destination.parent.mkdir(exist_ok=True)
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())


def _copy_key(db, tables, source, target, configured):
    key_file = source / "secrets" / "channel.key"
    ciphertexts = [
        (prefix + identity, token)
        for table, identity_field, credential, prefix in CREDENTIALS
        if table in tables
        for identity, token in db.execute(
            f"SELECT {identity_field}, {credential} FROM {table} WHERE {credential} IS NOT NULL"
        )
        if token
    ]
    if not configured and not key_file.exists():
        if ciphertexts:
            raise ValueError("找不到旧版凭据的加密密钥，请检查旧版数据的 secrets 目录")
        return
    try:
        key = configured.encode("ascii") if configured else _checked(key_file).read_bytes().strip()
        cipher = Fernet(key)
        for identity, token in ciphertexts:
            payload = json.loads(cipher.decrypt(token.encode("ascii")))
            if payload["channel_id"] != identity or not isinstance(payload["api_key"], str):
                raise ValueError
    except (InvalidToken, ValueError, TypeError, KeyError, OSError):
        raise ValueError("旧版加密密钥无法解密已保存的连接，请恢复对应原密钥") from None
    _write_private(target / "secrets" / "channel.key", key)
    return key


def _validate_configured_model(values):
    if set(values) != MODEL_SETTINGS:
        raise ValueError
    for value in values.values():
        if (
            not isinstance(value, str)
            or not value
            or value.strip() != value
            or "${" in value
            or any(ord(character) < 32 for character in value)
        ):
            raise ValueError
    if len(values["WORKBENCH_MODEL_NAME"]) > 200 or len(values["WORKBENCH_MODEL_API_KEY"]) > 2000:
        raise ValueError
    base_url = values["WORKBENCH_MODEL_BASE_URL"]
    parts = urlsplit(base_url)
    if (
        len(base_url) > 1000
        or "\\" in base_url
        or any(char.isspace() for char in base_url)
        or parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
        or parts.query
        or parts.port == 0
    ):
        raise ValueError
    return values


def _copy_configured_model(values, target, key):
    if not values.get("WORKBENCH_MODEL_API_KEY") and not values.get("WORKBENCH_MODEL_NAME"):
        return
    configured = {name: values.get(name) for name in MODEL_SETTINGS}
    if configured["WORKBENCH_MODEL_BASE_URL"] is None:
        configured["WORKBENCH_MODEL_BASE_URL"] = Settings.model_fields["model_base_url"].default
    try:
        _validate_configured_model(configured)
    except ValueError:
        logger.warning("旧版环境变量中的默认模型配置不完整或无效，请在桌面应用重新配置模型连接")
        return
    if key is None:
        key = Fernet.generate_key()
        _write_private(target / "secrets" / "channel.key", key)
    payload = json.dumps({"type": MODEL_RECORD_TYPE, "settings": configured}).encode()
    _write_private(target / "secrets" / "configured-model.enc", Fernet(key).encrypt(payload))


def read_configured_model(profile: Path) -> dict[str, str]:
    """Load the encrypted legacy default without applying an arbitrary environment file."""
    record = profile / "secrets" / "configured-model.enc"
    if not record.exists():
        return {}
    try:
        key = _checked(profile / "secrets" / "channel.key").read_bytes().strip()
        payload = json.loads(Fernet(key).decrypt(_checked(record).read_bytes()))
        if payload["type"] != MODEL_RECORD_TYPE or not isinstance(payload["settings"], dict):
            raise ValueError
        return _validate_configured_model(payload["settings"])
    except (OSError, InvalidToken, ValueError, KeyError, TypeError):
        raise ValueError("桌面资料中的旧版默认模型无法解密或配置无效") from None


def _copy_blob(source, target, key, expected_hash, matcher, copied):
    if (
        not isinstance(key, str)
        or not matcher.fullmatch(key)
        or key.split(".", 1)[0] != expected_hash
    ):
        raise ValueError("旧版数据中存在无效的附件或成果标识")
    destination = target / key
    if destination in copied:
        return destination
    target.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with _checked(source / key).open("rb") as original, destination.open("xb") as copy:
        while chunk := original.read(256 * 1024):
            digest.update(chunk)
            copy.write(chunk)
        copy.flush()
        os.fsync(copy.fileno())
    if digest.hexdigest() != expected_hash:
        raise ValueError("旧版附件或成果未通过内容校验，请先检查旧版数据")
    copied.add(destination)
    return destination


def _copy_artifacts(db, tables, source, target):
    copied = set()
    for table in MARKDOWN_STORES:
        if table in tables:
            for key, digest in db.execute(
                f"SELECT DISTINCT storage_key, content_hash FROM {table}"
            ):
                if key:
                    _copy_blob(source, target, key, digest, MD_KEY, copied)
    if "attachment_versions" in tables:
        # Deleted attachments retain bookkeeping rows. Their old bytes were removed on purpose.
        conditions = ""
        if any(column[1] == "state" for column in db.execute("PRAGMA table_info(attachments)")):
            conditions = "WHERE a.state IN ('active', 'hidden')"
        selection = (
            f"FROM attachment_versions v JOIN attachments a ON a.id=v.attachment_id {conditions}"
        )
        originals, copies = source / "attachments", target / "attachments"
        for key, digest in db.execute(f"SELECT DISTINCT v.storage_key, v.sha256 {selection}"):
            _copy_blob(originals, copies, key, digest, BLOB_KEY, copied)
        if "attachment_representations" in tables:
            for key, digest in db.execute(
                f"SELECT DISTINCT r.storage_key, r.sha256 FROM attachment_representations r "
                f"JOIN (SELECT v.id {selection}) active ON active.id=r.version_id"
            ):
                manifest = _copy_blob(originals, copies, key, digest, BLOB_KEY, copied)
                for asset in json.loads(manifest.read_bytes()).get("assets", []):
                    _copy_blob(
                        originals,
                        copies,
                        asset["storage_key"],
                        asset["sha256"],
                        BLOB_KEY,
                        copied,
                    )


def import_profile(source: Path, target: Path) -> None:
    """Publish a verified copy to an unused profile. Source files stay in place."""
    try:
        data, project = _find_source(source)
        target = target.resolve()
        if target.exists() or target.is_relative_to(data) or data.is_relative_to(target):
            raise ValueError("迁移要求使用尚未创建的桌面资料目录")
        target.parent.mkdir(parents=True, exist_ok=True)
        dotenv = project / ".env"
        values = dotenv_values(_checked(dotenv), interpolate=False) if dotenv.is_file() else {}
        with TemporaryDirectory(prefix=".mac-migration-", dir=target.parent) as temporary:
            stage = Path(temporary) / "profile"
            stage.mkdir(mode=0o700)
            database = stage / "workbench.db"
            tables = _backup(data, database)
            with closing(sqlite3.connect(database)) as connection:
                key = _copy_key(
                    connection,
                    tables,
                    data,
                    stage,
                    values.get("WORKBENCH_CREDENTIAL_KEY"),
                )
                _copy_configured_model(values, stage, key)
                _copy_artifacts(connection, tables, data / "artifacts", stage / "artifacts")
            staged_database = Database(
                URL.create("sqlite", database=str(database)).render_as_string(hide_password=False)
            )
            try:
                staged_database.migrate()
            except Exception:
                raise ValueError("无法将旧版数据库升级到当前版本，未启用迁移资料") from None
            finally:
                staged_database.close()
            if target.exists():
                raise ValueError("桌面资料目录已存在，迁移未覆盖现有资料")
            stage.rename(target)
    except (OSError, sqlite3.Error, TypeError, AttributeError, KeyError):
        raise ValueError("无法完整复制旧版数据，请检查数据库、附件和成果，再重试") from None
