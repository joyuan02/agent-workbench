"""Runtime controls share the task gate, including compatibility run endpoints."""

from sqlalchemy import select

from workbench.conversations.models import Conversation


def task_for_run(session, run):
    if run.conversation_id:
        return session.get(Conversation, run.conversation_id)
    if run.issue_id:
        return session.scalar(select(Conversation).where(Conversation.issue_id == run.issue_id))
    return None


def execution_allowed(session, run):
    from workbench.issues.models import Issue

    issue = session.get(Issue, run.issue_id) if run.issue_id else None
    if issue and issue.deleted_at is not None:
        return False
    task = task_for_run(session, run)
    return task is None or task.kind == "private" or task.stage == "running"
