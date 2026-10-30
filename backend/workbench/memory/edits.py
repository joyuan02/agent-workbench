"""One validation path for full edits and incremental owner-approved patches."""

from copy import deepcopy

from workbench.common import now
from workbench.errors import DomainError
from workbench.issues.service import lock_graph
from workbench.memory import service
from workbench.runtime.models import IssueRun, RunStep


def apply_edit(db, item, data, *, changed_ids=None):
    lock_graph(db)
    state = service.state_for(db, item)
    if not state:
        raise DomainError("memory_scope", "仅工作区任务支持记忆")
    if len({e.id for e in data.entries}) != len(data.entries):
        raise DomainError("memory_duplicate", "记忆条目编号不能重复")
    previous = {e["id"]: e for e in service.document_for(db, state).get("entries", [])}
    entries = []
    for entry in data.entries:
        if entry.scope == "branch":
            step = db.get(RunStep, entry.branch_id) if entry.branch_id else None
            run = db.get(IssueRun, step.issue_run_id) if step else None
            if not run or run.conversation_id != item.id:
                raise DomainError("memory_scope", "分支条目必须属于本任务步骤")
        for source_id in entry.sources:
            service.read_source(db, item, source_id, owner=True)
        old = previous.get(entry.id, {})
        if changed_ids is not None and entry.id not in changed_ids and old:
            entries.append(deepcopy(old))
            continue
        entries.append(
            {
                **entry.model_dump(),
                "created_at": old.get("created_at", now()),
                "updated_at": now(),
                "author": "user",
                "accepted_by_user": entry.status == "valid",
            }
        )
    document = service.document_for(db, state)
    ids = {e["id"] for e in entries}
    for entry in entries:
        if entry.get("supersedes"):
            if entry["supersedes"] not in ids or entry["supersedes"] == entry["id"]:
                raise DomainError("memory_supersedes", "取代关系必须指向另一个当前条目")
            next(e for e in entries if e["id"] == entry["supersedes"])["status"] = "superseded"
    document["entries"] = entries
    by_id = {e["id"]: e for e in entries}
    for entry in entries:
        visited = set()
        current = entry
        while current.get("supersedes"):
            if current["id"] in visited:
                raise DomainError("memory_supersedes", "取代关系不能形成循环")
            visited.add(current["id"])
            current = by_id[current["supersedes"]]
    service.commit(
        db,
        item,
        document,
        expected_revision=data.expected_revision,
        expected_epoch=data.expected_epoch,
        reason="user_edit" if changed_ids is None else "user_delta",
        renew=True,
    )
    return service.describe(db, item)
