"""Explicit project facts, independent of task hierarchy or access to other conversations."""

from sqlalchemy import select

from workbench.assurance.models import NotebookRevision
from workbench.assurance.schemas import Notebook
from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.errors import Conflict
from workbench.issues.models import Issue


def current_book(session, identity):
    row = session.scalar(
        select(NotebookRevision)
        .where(NotebookRevision.conversation_id == identity)
        .order_by(NotebookRevision.revision.desc())
        .limit(1)
    )
    return row, Notebook.model_validate(row.data if row else {})


def source_for(session, task):
    if not task.project_id:
        return None
    sources = []
    for item in session.scalars(
        select(Conversation)
        .join(Issue, Issue.id == Conversation.issue_id)
        .where(
            Conversation.project_id == task.project_id,
            Conversation.kind == "workspace",
            Issue.deleted_at.is_(None),
        )
    ):
        row, book = current_book(session, item.id)
        if book.share_project_parameters:
            sources.append((item, row, book))
    if len(sources) > 1:
        raise Conflict("该项目存在多个共享参数源，请先保留一个基准来源")
    return sources[0] if sources else None


def prepare(session, task, book):
    local = book.model_copy(deep=True)
    effective = book.model_copy(deep=True)
    source = source_for(session, task)
    metadata = {"shared_sources": [], "inherited_parameter_keys": [], "inherited_check_keys": []}
    if not source or source[0].id == task.id:
        return effective, local, metadata
    item, row, shared = source
    parameters = {p.key: p for p in shared.parameters}
    checks = {c.key: c.model_copy(update={"hard": False}) for c in shared.checks}
    for parameter in local.parameters:
        if parameter.key in parameters and parameter != parameters[parameter.key]:
            raise Conflict("共享基准参数不能在本任务覆盖；变化情景请使用新编号：" + parameter.key)
    for check in local.checks:
        if check.key in checks and check != checks[check.key]:
            raise Conflict("共享核算关系不能直接覆盖，请复制并使用新编号：" + check.key)
    local.parameters = [p for p in local.parameters if p.key not in parameters]
    local.checks = [c for c in local.checks if c.key not in checks]
    effective.parameters = [*parameters.values(), *local.parameters]
    effective.checks = [*checks.values(), *local.checks]
    if len(effective.parameters) > 60 or len(effective.checks) > 30:
        raise Conflict("共享与本任务的参数或关系较多，请先拆分核算范围")
    metadata = {
        "shared_sources": [
            {
                "conversation_id": item.id,
                "title": item.title,
                "revision": row.revision,
                "content_hash": fingerprint(
                    {
                        "parameters": [p.model_dump() for p in shared.parameters],
                        "checks": [c.model_dump() for c in shared.checks],
                    }
                ),
            }
        ],
        "inherited_parameter_keys": list(parameters),
        "inherited_check_keys": list(checks),
    }
    return effective, local, metadata


def validate_sharing(session, task, book):
    if not book.share_project_parameters:
        return
    if task.kind != "workspace" or not task.project_id:
        raise Conflict("请先将工作区任务归入项目，再设为共享参数源")
    existing = source_for(session, task)
    if existing and existing[0].id != task.id:
        raise Conflict("该项目已有共享参数源，请先关闭原来源再切换")
    from workbench.conversations.models import ConversationExecution

    if any(
        e.inputs.get("cases")
        for e in session.scalars(
            select(ConversationExecution).where(ConversationExecution.conversation_id == task.id)
        )
    ):
        raise Conflict("诊断案例的参数先保留于本任务，不能共享给整个项目")
