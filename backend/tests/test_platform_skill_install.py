import runpy
import sqlite3
from pathlib import Path

from sqlalchemy import select, text

from workbench.catalog.models import Agent, AgentVersion, SkillVersion
from workbench.config import PROJECT_ROOT
from workbench.skills.packages import packages_from_files
from workbench.skills.service import import_packages

installer = runpy.run_path(str(PROJECT_ROOT / "scripts" / "install_platform_skills.py"))
install_platform_skills = installer["install_platform_skills"]


def test_platform_skill_install_preserves_old_packages_bindings_and_backups(
    client, database, settings, tmp_path: Path
):
    with database.transaction() as session:
        old = import_packages(
            session,
            packages_from_files(
                {"SKILL.md": b"---\nname: planning-with-files\n---\n# Original\nKeep me.\n"},
                {"kind": "github", "commit": "original-commit"},
            ),
        )["skills"][0]["id"]
        agent = session.scalar(select(AgentVersion).order_by(AgentVersion.id))
        agent.config = {**agent.config, "skill_version_ids": [old]}
        versions_before = [(v.id, v.config) for v in session.scalars(select(AgentVersion))]
        agents_before = [(a.id, a.name, a.revision) for a in session.scalars(select(Agent))]
        old_skill = session.get(SkillVersion, old)
        old_before = (old_skill.content, old_skill.source, old_skill.package_hash)
        count_before = len(session.scalars(select(SkillVersion)).all())
    settings.credential_key_file.parent.mkdir(parents=True, exist_ok=True)
    settings.credential_key_file.write_bytes(b"preserve-this-key")
    backups = tmp_path / "backups"

    dry = install_platform_skills(settings, backup_root=backups)
    assert dry["mode"] == "dry-run" and dry["backup"] is None
    assert {s["status"] for s in dry["skills"]} == {"created"}
    assert not backups.exists()
    with database.transaction() as session:
        assert len(session.scalars(select(SkillVersion)).all()) == count_before

    applied = install_platform_skills(settings, apply=True, backup_root=backups)
    assert applied["created"] == 2
    backup_path = Path(applied["backup"])
    assert backup_path.is_file() and backup_path.parent == backups
    with sqlite3.connect(backup_path) as snapshot:
        assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert snapshot.execute("SELECT count(*) FROM skill_versions").fetchone()[0] == count_before
        assert (
            snapshot.execute("SELECT content FROM skill_versions WHERE id=?", (old,)).fetchone()[0]
            == old_before[0]
        )
    with database.transaction() as session:
        old_skill = session.get(SkillVersion, old)
        assert (old_skill.content, old_skill.source, old_skill.package_hash) == old_before
        assert [(v.id, v.config) for v in session.scalars(select(AgentVersion))] == versions_before
        assert [(a.id, a.name, a.revision) for a in session.scalars(select(Agent))] == agents_before
        imported = [session.get(SkillVersion, s["id"]) for s in applied["skills"]]
        assert {s.name for s in imported} == {"planning-with-files", "platform-guide"}
        assert all(s.source["kind"] == "platform" for s in imported)
        bindings = {
            skill_id
            for _, config in versions_before
            for skill_id in config.get("skill_version_ids", [])
        }
        assert all(s.id not in bindings for s in imported)
        assert session.execute(text("PRAGMA foreign_key_check")).first() is None
    assert settings.credential_key_file.read_bytes() == b"preserve-this-key"

    repeated = install_platform_skills(settings, apply=True, backup_root=backups)
    assert repeated["backup"] is None
    assert {s["status"] for s in repeated["skills"]} == {"existing"}
    assert len(list(backups.iterdir())) == 1
    with database.transaction() as session:
        assert len(session.scalars(select(SkillVersion)).all()) == count_before + 2
