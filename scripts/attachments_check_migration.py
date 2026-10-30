"""Check the upgrade on a SQLite backup; never opens the source writable."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def counts(connection):
    names = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    return {
        name: connection.execute(
            'SELECT COUNT(*) FROM "' + name.replace('"', '""') + '"'
        ).fetchone()[0]
        for name in names
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if not source.is_file() or output.exists() or source == output:
        raise RuntimeError("Require an existing source and a new snapshot destination")
    output.parent.mkdir(parents=True, exist_ok=True)
    readonly = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    snapshot = sqlite3.connect(output)
    try:
        readonly.backup(snapshot)
    finally:
        readonly.close()
        snapshot.close()
    with sqlite3.connect(output) as connection:
        before = counts(connection)
        old_version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    from workbench.db import Database

    database = Database("sqlite:///" + str(output))
    try:
        database.migrate()
    finally:
        database.close()
    with sqlite3.connect(output) as connection:
        after = counts(connection)
        new_version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        preserved = all(after.get(table) == count for table, count in before.items())
    if not preserved or foreign_keys:
        raise RuntimeError("Upgrade changed historical row counts or violated foreign keys")
    report = {
        "source_open_mode": "read_only",
        "snapshot": str(output),
        "source_revision": old_version,
        "target_revision": new_version,
        "historical_row_counts_preserved": preserved,
        "foreign_key_violations": len(foreign_keys),
        "new_tables": sorted(set(after) - set(before)),
        "business_worker_started": False,
    }
    output.with_suffix(".migration.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
