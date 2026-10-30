"""Task numbers are allocated under the graph lock and are never recycled."""

from sqlalchemy import update

from workbench.errors import Conflict
from workbench.issues.models import TaskNumberCounter


def allocate_number(session):
    value = session.scalar(
        update(TaskNumberCounter)
        .where(TaskNumberCounter.namespace == "MAC")
        .values(next_number=TaskNumberCounter.next_number + 1)
        .returning(TaskNumberCounter.next_number)
    )
    if value is None:
        raise Conflict("任务编号序列未初始化，请执行数据库迁移")
    return value - 1


def task_code(issue):
    return f"MAC-{issue.task_number:04d}" if issue and issue.task_number is not None else None


def deleted_task(session, conversation):
    from workbench.issues.models import Issue

    issue = session.get(Issue, conversation.issue_id) if conversation.issue_id else None
    return issue is not None and issue.deleted_at is not None


def assert_available(session, conversation):
    if deleted_task(session, conversation):
        raise Conflict("任务已删除，请先恢复；恢复后需手动开始运行")
