"""Recoverable deletion stops dispatch while keeping immutable history readable."""

from sqlalchemy import select

from workbench.common import fingerprint, now
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.conversations.stages import stop_execution
from workbench.errors import Conflict, DomainError
from workbench.issues.identity import task_code
from workbench.issues.models import Issue, IssueRevision, TaskLifecycleCommand
from workbench.issues.service import lock_graph
from workbench.permissions.models import ToolOperation
from workbench.permissions.policy import write_audit
from workbench.runtime.models import ACTIVE_STATUSES, IssueRun
from workbench.runtime.service import apply_action


def task_issue(session, item):
    if item.kind != "workspace" or not item.issue_id:
        raise DomainError("task_only", "此操作只适用于任务")
    return session.get(Issue, item.issue_id)


def descendants(session, root_id):
    rows = list(session.scalars(select(Issue)))
    found = {root_id}
    while True:
        children = {row.id for row in rows if row.parent_id in found}
        if children <= found:
            return [row for row in rows if row.id in found and row.id != root_id]
        found |= children


def deletion_preview(session, item):
    root = task_issue(session, item)
    children = [child for child in descendants(session, root.id) if child.deleted_at is None]
    snapshots = [
        {
            "issue_id": row.id,
            "task_code": task_code(row),
            "title": row.title,
            "revision": row.revision,
        }
        for row in sorted(children, key=lambda i: i.task_number or 0)
    ]
    return {
        "conversation_id": item.id,
        "task_code": task_code(root),
        "title": item.title,
        "stage": item.stage,
        "revision": item.revision,
        "deleted": root.deleted_at is not None,
        "children": snapshots,
        "scope_hash": fingerprint(
            {"issue": root.id, "revision": item.revision, "children": snapshots}
        ),
    }


def replay(session, item, data, key, action):
    digest = fingerprint({"action": action, **data.model_dump()})
    previous = session.scalar(
        select(TaskLifecycleCommand).where(
            TaskLifecycleCommand.conversation_id == item.id, TaskLifecycleCommand.request_key == key
        )
    )
    if previous and previous.request_hash != digest:
        raise Conflict("同一请求标识不能用于不同的任务操作")
    return digest, previous


def cancel_task_work(session, issue_id, item=None):
    executions = (
        list(
            session.scalars(
                select(ConversationExecution).where(
                    ConversationExecution.conversation_id == item.id
                )
            )
        )
        if item is not None
        else []
    )
    for execution in executions:
        if execution.status == "draft":
            execution.status = "cancelled"
        else:
            stop_execution(session, execution, cancel=True)
    runs = list(
        session.scalars(
            select(IssueRun).where(
                IssueRun.issue_id == issue_id, IssueRun.status.in_(ACTIVE_STATUSES)
            )
        )
    )
    for run in runs:
        if run.status != "cancel_requested":
            apply_action(session, run.id, "cancel")
    pending = list(
        session.scalars(
            select(ToolOperation)
            .join(IssueRun, IssueRun.id == ToolOperation.issue_run_id)
            .where(IssueRun.issue_id == issue_id, ToolOperation.status == "pending")
        )
    )
    for operation in pending:
        operation.status, operation.decided_at = "denied", now()
        operation.result = {
            "status": "denied",
            "code": "task_deleted",
            "message": "任务已删除，待确认操作已失效",
        }


def detach_parent(session, child):
    child.parent_id = None
    child.revision += 1
    revision = session.scalar(
        select(IssueRevision)
        .where(IssueRevision.issue_id == child.id)
        .order_by(IssueRevision.version.desc())
        .limit(1)
    )
    if revision is not None:
        session.add(
            IssueRevision(issue_id=child.id, version=child.revision, config=revision.config)
        )


def delete_task(session, item, data, key):
    lock_graph(session)
    session.refresh(item)
    digest, previous = replay(session, item, data, key, "delete")
    if previous:
        return {"issue_ids": previous.issue_ids, "replayed": True}
    preview = deletion_preview(session, item)
    if preview["deleted"]:
        raise Conflict("任务已经删除")
    if item.revision != data.expected_revision or preview["scope_hash"] != data.scope_hash:
        raise Conflict("任务或子任务已变化，请重新查看删除范围")
    root = task_issue(session, item)
    selected = [root]
    if data.include_children:
        selected += [row for row in descendants(session, root.id) if row.deleted_at is None]
    ids = {row.id for row in selected}
    # Deleting only a parent promotes its live direct children, preserving inputs
    # already frozen by their running executions. No unrelated task is cascaded.
    for child in session.scalars(
        select(Issue).where(Issue.parent_id.in_(ids), Issue.deleted_at.is_(None))
    ):
        if child.id not in ids:
            detach_parent(session, child)
            wrapper = session.scalar(select(Conversation).where(Conversation.issue_id == child.id))
            if wrapper:
                wrapper.revision += 1
    wrappers = {
        row.issue_id: row
        for row in session.scalars(select(Conversation).where(Conversation.issue_id.in_(ids)))
    }
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, *(wrapper.id for wrapper in wrappers.values()))
    for issue in selected:
        wrapper = wrappers.get(issue.id)
        if wrapper:
            wrapper.stage = "prepare"
            wrapper.revision += 1
        cancel_task_work(session, issue.id, wrapper)
        from workbench.runtime.delivery_models import ReviewNote

        if wrapper:
            for note in session.scalars(
                select(ReviewNote).where(
                    ReviewNote.conversation_id == wrapper.id, ReviewNote.status == "queued"
                )
            ):
                note.status = "cancelled"
        issue.deleted_at = now()
    ordered = sorted(ids)
    session.add(
        TaskLifecycleCommand(
            conversation_id=item.id,
            request_key=key,
            request_hash=digest,
            action="delete",
            issue_ids=ordered,
        )
    )
    write_audit(
        session,
        "task.delete",
        "删除任务",
        {
            "task_code": task_code(root),
            "issue_ids": ordered,
            "include_children": data.include_children,
        },
    )
    session.flush()
    return {"issue_ids": ordered, "replayed": False}


def restore_task(session, item, data, key):
    lock_graph(session)
    session.refresh(item)
    digest, previous = replay(session, item, data, key, "restore")
    if previous:
        return item
    issue = task_issue(session, item)
    if issue.deleted_at is None:
        raise Conflict("任务未删除")
    if item.revision != data.expected_revision:
        raise Conflict("任务已变化，请刷新后恢复")
    if issue.parent_id:
        parent = session.get(Issue, issue.parent_id)
        if parent and parent.deleted_at is not None:
            detach_parent(session, issue)
    issue.deleted_at = None
    item.stage, item.archived = "prepare", False
    item.revision += 1
    session.add(
        TaskLifecycleCommand(
            conversation_id=item.id,
            request_key=key,
            request_hash=digest,
            action="restore",
            issue_ids=[issue.id],
        )
    )
    write_audit(
        session,
        "task.restore",
        "恢复任务，等待手动开始",
        {"task_code": task_code(issue), "issue_id": issue.id},
    )
    session.flush()
    return item
