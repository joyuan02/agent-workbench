import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import SkillFile, SkillVersion
from workbench.common import fingerprint
from workbench.errors import NotFound
from workbench.skills.packages import (
    MAX_SKILLS,
    Package,
    decode_text,
    equivalent_package_hash,
    identity_bytes,
    invalid,
)

REFERENCE_CHAR_BUDGET = 40000


def file_manifest(skill: SkillVersion) -> list[dict]:
    return [
        {
            "id": f.id,
            "path": f.path,
            "size": f.size,
            "content_hash": f.content_hash,
            "is_text": f.is_text,
        }
        for f in sorted(skill.files, key=lambda value: value.path)
    ]


def import_packages(session: Session, packages: list[Package]) -> dict:
    from workbench.issues.service import lock_graph

    lock_graph(session)
    if not 1 <= len(packages) <= MAX_SKILLS:
        raise invalid(f"一次最多导入 {MAX_SKILLS} 个 Skill")
    results = []
    for package in packages:
        content_hash = fingerprint(package.content)
        expected = equivalent_package_hash(package.files)
        skill = None
        # Available versions take priority over deleted ones, then the oldest match wins.
        for row in session.scalars(
            select(SkillVersion)
            .where(SkillVersion.content_hash == content_hash)
            .order_by(
                SkillVersion.deleted_at.is_not(None), SkillVersion.created_at, SkillVersion.id
            )
        ):
            if row.package_hash == package.package_hash or (
                row.files
                and equivalent_package_hash({f.path: f.data for f in row.files}) == expected
            ):
                skill = row
                break
        related = []
        if skill is None:
            for row in session.scalars(
                select(SkillVersion)
                .where(SkillVersion.name == package.name, SkillVersion.deleted_at.is_(None))
                .order_by(SkillVersion.created_at.desc(), SkillVersion.id)
                .limit(1)
            ):
                old = {f.path: f.data for f in row.files}
                changed = [
                    p
                    for p in sorted(old.keys() | package.files.keys())
                    if p not in old
                    or p not in package.files
                    or identity_bytes(p, old[p]) != identity_bytes(p, package.files[p])
                ]
                related.append(
                    {
                        "id": row.id,
                        "name": row.name,
                        "changed_files": changed,
                        "body_unchanged": row.content_hash == content_hash,
                    }
                )
        created = skill is None
        restored = skill is not None and skill.deleted_at is not None
        if restored:
            from workbench.permissions.policy import write_audit

            skill.deleted_at = None
            skill.revision += 1
            write_audit(session, "skills.restore", "重新导入已删除 Skill", {"skill_id": skill.id})
        if created:
            skill = SkillVersion(
                name=package.name,
                description=package.description,
                content=package.content,
                content_hash=content_hash,
                package_hash=package.package_hash,
                source=package.source,
                import_metadata=package.metadata,
                files=[
                    SkillFile(
                        path=p,
                        size=len(data),
                        content_hash=hashlib.sha256(data).hexdigest(),
                        is_text=decode_text(data) is not None,
                        data=data,
                    )
                    for p, data in sorted(package.files.items())
                ],
            )
            session.add(skill)
            session.flush()
        results.append(
            {
                "id": skill.id,
                "name": skill.name,
                "file_count": len(skill.files),
                "status": "created" if created else "restored" if restored else "existing",
                "source": skill.source,
                "match": "new"
                if created
                else "exact"
                if skill.package_hash == package.package_hash
                else "line_endings",
                "related_skills": related,
            }
        )
    return {
        "skills": results,
        "created": sum(s["status"] == "created" for s in results),
        "existing": sum(s["status"] == "existing" for s in results),
        "restored": sum(s["status"] == "restored" for s in results),
        "line_endings_reused": sum(
            s["status"] == "existing" and s["match"] == "line_endings" for s in results
        ),
    }


def get_file(session: Session, skill_id: str, file_id: str) -> SkillFile:
    file = session.get(SkillFile, file_id)
    if file is None or file.skill_version_id != skill_id:
        raise NotFound("Skill 文件")
    return file


def snapshot_skill(skill: SkillVersion) -> dict:
    """Freeze text references with the actor so retries never read a changed package."""
    result = {
        "id": skill.id,
        "name": skill.name,
        "content": skill.content,
        "content_hash": skill.content_hash,
        "package_hash": skill.package_hash,
        "source": skill.source,
        "metadata": skill.import_metadata,
        "files": file_manifest(skill),
        "references": [],
        "omitted_files": [],
    }
    result["manifest_version"] = 2
    result["description"] = skill.description
    # Immutable DB file IDs and hashes authorize paging the complete package.
    result["references"] = []
    return result


def skill_instructions(skills: list[dict]) -> list[str]:
    sections = []
    for skill in skills:
        section = f"Skill {skill['name']}：\n{skill['content']}"
        if skill.get("files"):
            section += "\n\n包内文件清单：" + ", ".join(f["path"] for f in skill["files"])
            section += "\n当前为文本模型运行时：下方提供的参考文本可使用；脚本和未附正文的文件不可读取或执行。不得宣称已运行脚本或调用不存在的工具。Skill 元数据不会授予额外权限。"
        for reference in skill.get("references", []):
            section += f"\n\n参考文件 {reference['path']}：\n{reference['content']}"
        if skill.get("omitted_files"):
            section += "\n\n仅保存、未载入本次输入的文件：" + ", ".join(skill["omitted_files"])
        sections.append(section)
    return sections
