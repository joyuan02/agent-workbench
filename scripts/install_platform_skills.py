"""Explicit, backup-first import of the bundled platform Skills; dry-run by default."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy.engine import make_url  # noqa: E402

from workbench.config import PROJECT_ROOT, Settings  # noqa: E402
from workbench.db import Database  # noqa: E402
from workbench.skills.packages import checked_files, packages_from_files  # noqa: E402
from workbench.skills.service import import_packages  # noqa: E402

SKILL_NAMES = ("planning-with-files", "platform-guide")
UPSTREAM = {
    "repository": "OthmanAdi/planning-with-files",
    "version": "3.25.2",
    "commit": "dcdfb278de53fdb69b2067ea173dbb1de45345a3",
    "entrypoint_sha256": "da62852b8650028fa7d026dc075e2cc882404989bd6cb310fd5359a4acb48719",
}


def bundled_packages(package_root: Path | None = None) -> list:
    root = package_root or PROJECT_ROOT / "platform_skills"
    packages = []
    for name in SKILL_NAMES:
        directory = root / name
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError(f"缺少平台 Skill 目录：{name}")
        files = []
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise ValueError("平台 Skill 包不能包含符号链接")
            if path.is_file():
                files.append((path.relative_to(directory).as_posix(), path.read_bytes()))
        source = {"kind": "platform", "path": f"platform_skills/{name}"}
        if name == "planning-with-files":
            source["upstream"] = dict(UPSTREAM)
        else:
            source["provenance"] = "Agent Workbench platform APIs and capability catalog"
        parsed = packages_from_files(checked_files(files), source)
        if len(parsed) != 1 or parsed[0].name != name:
            raise ValueError(f"平台 Skill 包入口或名称不符：{name}")
        packages.extend(parsed)
    return packages


def sqlite_path(settings: Settings) -> Path:
    # Do not create directories or connect through the runtime before the backup.
    url = make_url(settings.database_url)
    if not url.drivername.startswith("sqlite") or url.database in (None, "", ":memory:"):
        raise ValueError("本安装工具只支持已有的 SQLite 文件数据库，不会创建数据库或执行迁移")
    path = Path(url.database)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    if not path.is_file():
        raise ValueError("数据库文件不存在；请先按项目正常流程初始化，本工具不执行迁移")
    return path


def read_only_connection(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)


def import_preview(database_path: Path, packages: list) -> list[dict]:
    result = []
    try:
        with closing(read_only_connection(database_path)) as connection:
            for package in packages:
                row = connection.execute(
                    "SELECT id, deleted_at FROM skill_versions WHERE package_hash=?",
                    (package.package_hash,),
                ).fetchone()
                result.append(
                    {
                        "name": package.name,
                        "package_hash": package.package_hash,
                        "file_count": len(package.files),
                        "status": (
                            "created"
                            if row is None
                            else "restored"
                            if row[1] is not None
                            else "existing"
                        ),
                    }
                )
    except sqlite3.DatabaseError as exc:
        raise ValueError(
            "数据库缺少所需 Skill 包结构；请先完成项目正常迁移，本工具不执行迁移"
        ) from exc
    return result


def online_backup(database_path: Path, backup_root: Path) -> Path:
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = backup_root / f"platform-skills-before-import-{stamp}-{uuid4().hex}.sqlite3"
    backup_path.touch(exist_ok=False)
    # SQLite online backup includes committed WAL contents. No key files are modified.
    with (
        closing(read_only_connection(database_path)) as source,
        closing(sqlite3.connect(backup_path)) as target,
    ):
        source.backup(target)
        if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("SQLite 备份完整性检查失败，未执行导入")
        # Keep the snapshot self-contained, independent of a WAL sidecar.
        if target.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise RuntimeError("SQLite 备份封存失败，未执行导入")
    return backup_path


def install_platform_skills(
    settings: Settings,
    *,
    apply: bool = False,
    package_root: Path | None = None,
    backup_root: Path | None = None,
) -> dict:
    packages = bundled_packages(package_root)
    database_path = sqlite_path(settings)
    preview = import_preview(database_path, packages)
    result = {"mode": "apply" if apply else "dry-run", "backup": None, "skills": preview}
    if not apply or all(skill["status"] == "existing" for skill in preview):
        return result
    backup_path = online_backup(database_path, backup_root or PROJECT_ROOT / "data" / "backups")
    result["backup"] = str(backup_path)
    database = Database(f"sqlite:///{database_path.as_posix()}")
    try:
        with database.transaction() as session:
            imported = import_packages(session, packages)
        result.update(imported)
    finally:
        database.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="先在线备份，再显式导入；默认只读预览")
    args = parser.parse_args()
    try:
        result = install_platform_skills(Settings(), apply=args.apply)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
