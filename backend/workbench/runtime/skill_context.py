"""Bound skill catalog and immutable, paged package sources; scripts are text only."""

ENTRYPOINT_INLINE_CHARS = 8000


def skill_context(skills, goal, *, script_execution=False, catalog_only=False):
    sources = {}
    sections = []
    for skill in skills:
        identity = "skill:" + skill["id"]
        sources[identity] = {
            "id": identity,
            "kind": "skill",
            "name": skill["name"],
            "version_id": skill["id"],
            "hash": skill["content_hash"],
            "content": skill["content"],
            "access": "loaded"
            if not catalog_only and len(skill["content"]) <= ENTRYPOINT_INLINE_CHARS
            else "available",
        }
        files = []
        if skill.get("manifest_version") == 2:
            for ref in skill.get("files", []):
                rid = identity + ":" + ref["path"]
                if ref["is_text"]:
                    sources[rid] = {
                        "id": rid,
                        "kind": "skill_file",
                        "name": ref["path"],
                        "version_id": skill["id"],
                        "hash": ref["content_hash"],
                        "file_id": ref["id"],
                        "size": ref["size"],
                    }
                files.append(
                    {
                        "source_id": rid,
                        "path": ref["path"],
                        "readable": ref["is_text"],
                        "bytes": ref["size"],
                    }
                )
        else:
            for ref in skill.get("references", []):
                rid = identity + ":" + ref["path"]
                sources[rid] = {
                    "id": rid,
                    "kind": "skill_reference",
                    "name": ref["path"],
                    "version_id": skill["id"],
                    "hash": ref["content_hash"],
                    "content": ref["content"],
                }
                files.append({"source_id": rid, "readable": True})
        import json

        loaded = not catalog_only and len(skill["content"]) <= ENTRYPOINT_INLINE_CHARS
        sections.append(
            f"已绑定 Skill {skill['name']}（版本 {skill['id']}，入口来源 {identity}，入口状态：{'已加载' if loaded else '按需完整读取'}）：\n"
            + (skill["content"] if loaded else skill.get("description", ""))
            + "\n支持文件清单："
            + json.dumps(files, ensure_ascii=False)
            + "\n使用本次实际提供的原文工具或执行环境读取完整冻结文件。绑定的 Skill 应按任务需要使用；未读取不能声称已加载。"
            + ("入口尚未加载；执行该Skill方法前必须分页读完其入口。" if not loaded else "")
            + (
                "脚本仅可在本次获授权的隔离执行环境中运行，导入本身不授予额外权限。"
                if script_execution
                else "脚本可作为文本阅读，不能执行，也不授予权限。"
            )
        )
    return sections, sources
