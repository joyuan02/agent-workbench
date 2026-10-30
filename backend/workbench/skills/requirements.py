"""Optional metadata is advisory; importing a Skill never grants capabilities."""


def requirements(metadata, selected=()):
    raw = metadata.get("metadata", metadata)
    declaration = raw.get("workbench", {}) if isinstance(raw, dict) else {}
    if not isinstance(declaration, dict):
        return {"declared": {}, "missing_capability_ids": []}
    ids = declaration.get("requires_capabilities", [])
    ids = (
        [i for i in ids if isinstance(i, str) and len(i) <= 100][:30]
        if isinstance(ids, list)
        else []
    )
    return {
        "declared": {
            k: declaration[k] for k in ("tags", "environment", "commands") if k in declaration
        },
        "required_capability_ids": ids,
        "missing_capability_ids": sorted(set(ids) - set(selected)),
        "authority": "advisory_only",
    }
