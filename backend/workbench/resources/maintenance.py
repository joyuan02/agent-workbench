"""Conservative, explicit collection of old unreferenced content-addressed blobs."""

import re

from sqlalchemy import select

from workbench.common import fingerprint, now
from workbench.db import Base
from workbench.errors import Conflict, DomainError


def preview(session, store):
    # Search every persisted column, including frozen manifests and nested JSON receipts.
    # A false positive retains a blob; it never causes referenced data to be removed.
    mentioned = set()
    for mapper in Base.registry.mappers:
        for row in session.execute(select(*mapper.columns)):
            for value in row:
                mentioned.update(h + ".md" for h in re.findall(r"[a-f0-9]{64}", str(value)))
    cutoff = now() - 7 * 86400
    candidates, retained = [], 0
    for path in store.root.glob("*.md"):
        if not re.fullmatch(r"[a-f0-9]{64}\.md", path.name) or path.is_symlink():
            continue
        stat = path.stat()
        if path.name in mentioned or stat.st_mtime > cutoff:
            retained += 1
            continue
        candidates.append({"key": path.name, "bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns})
    candidates.sort(key=lambda item: item["key"])
    return {
        "inventory_hash": fingerprint(candidates),
        "candidates": candidates,
        "bytes": sum(c["bytes"] for c in candidates),
        "retained": retained,
        "minimum_age_days": 7,
    }


def collect(session, store, expected_hash):
    from workbench.issues.service import lock_graph
    from workbench.permissions.policy import write_audit

    lock_graph(session)
    current = preview(session, store)
    if current["inventory_hash"] != expected_hash:
        raise Conflict("清理候选已变化，请重新预览")
    if len(current["candidates"]) > 1000:
        raise DomainError("cleanup_limit", "一次最多清理1000个文件")
    for candidate in current["candidates"]:
        (store.root / candidate["key"]).unlink()
    result = {"removed": len(current["candidates"]), "bytes": current["bytes"]}
    write_audit(session, "storage.cleanup", "清理已预览且超过七天的无引用文件", result)
    return result
