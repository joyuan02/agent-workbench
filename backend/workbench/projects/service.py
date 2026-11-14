from sqlalchemy import func, or_, select

from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.models import Issue
from workbench.projects.models import Project


def get_project(db, identity, *, writable=False):
    if identity is None:
        return None
    row = db.get(Project, identity)
    if not row:
        raise NotFound("项目")
    if writable and row.archived:
        raise Conflict("项目已归档，请先恢复后再添加或移入任务")
    return row


def describe_project(db, row):
    counts = dict(
        db.execute(
            select(Conversation.stage, func.count())
            .outerjoin(Issue, Issue.id == Conversation.issue_id)
            .where(
                Conversation.project_id == row.id,
                Issue.deleted_at.is_(None),
                Conversation.archived.is_(False),
            )
            .group_by(Conversation.stage)
        ).all()
    )
    return {
        "id": row.id,
        "title": row.title,
        "background": row.background,
        "revision": row.revision,
        "archived": row.archived,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "task_count": sum(counts.values()),
        "stages": counts,
    }


def assign_project(db, item, project_id, *, include_children=False, expected_project_id=None):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    if item.kind != "workspace":
        raise DomainError("project_workspace", "项目归类适用于工作区任务")
    from workbench.issues.identity import assert_available

    assert_available(db, item)
    if expected_project_id != item.project_id:
        raise Conflict("任务归属已改变，请刷新后重试")
    get_project(db, project_id, writable=True)
    issue = db.get(Issue, item.issue_id)
    parent = (
        db.scalar(select(Conversation).where(Conversation.issue_id == issue.parent_id))
        if issue.parent_id
        else None
    )
    if parent and parent.project_id != project_id:
        raise Conflict("请移动父任务及其子任务，或先解除当前任务的父任务关系")
    ids = {item.issue_id}
    while True:
        more = set(db.scalars(select(Issue.id).where(Issue.parent_id.in_(ids))))
        if more <= ids:
            break
        ids |= more
    rows = list(db.scalars(select(Conversation).where(Conversation.issue_id.in_(ids))))
    if len(rows) > 1 and not include_children:
        raise Conflict("此任务有子任务，请勾选整组移动；不会只移动父任务")
    from workbench.project_workflows.reservations import assert_free

    assert_free(db, *(child.id for child in rows))
    for child in rows:
        child.project_id = project_id
    return {"moved": len(rows), "project_id": project_id}


def validate_membership(db, data, item=None):
    project_id = (
        data.project_id if "project_id" in data.model_fields_set or not item else item.project_id
    )
    if getattr(data, "kind", item.kind if item else "workspace") == "private" and project_id:
        raise DomainError("private_project", "私聊不直接归入工作区项目，请通过关联任务使用授权资料")
    parent = (
        db.scalar(select(Conversation).where(Conversation.issue_id == data.parent_issue_id))
        if data.parent_issue_id
        else None
    )
    if parent and "project_id" not in data.model_fields_set and not item:
        project_id = parent.project_id
    if parent and parent.project_id != project_id:
        raise Conflict("父子任务应归属同一项目，请选择同项目的父任务")
    if not item or project_id != item.project_id:
        get_project(db, project_id, writable=True)
    if item and project_id != item.project_id:
        children = db.scalar(select(Issue.id).where(Issue.parent_id == item.issue_id).limit(1))
        if children:
            raise Conflict("请通过“移动项目”整组移动此任务和子任务")
    return project_id


def describe_background(project):
    if not project.background.strip():
        return None
    return {
        "id": project.id,
        "title": project.title,
        "revision": project.revision,
        "content": project.background,
        "content_hash": fingerprint(project.background),
    }


def background_snapshot(db, item):
    if not item.use_project_background or not item.project_id:
        return None
    return describe_background(get_project(db, item.project_id))


def ancestor_chain(db, item):
    from workbench.issues.identity import task_code

    ancestors, visited = [], {item.issue_id}
    issue = db.get(Issue, item.issue_id) if item.issue_id else None
    current = issue
    while current and current.parent_id and current.parent_id not in visited:
        visited.add(current.parent_id)
        current = db.get(Issue, current.parent_id)
        parent = (
            db.scalar(select(Conversation).where(Conversation.issue_id == current.id))
            if current
            else None
        )
        if parent:
            ancestors.append(
                {
                    "id": parent.id,
                    "issue_id": parent.issue_id,
                    "title": parent.title,
                    "task_code": task_code(current),
                    "project_id": parent.project_id,
                    "archived": parent.archived,
                    "deleted_at": current.deleted_at,
                }
            )
    return list(reversed(ancestors))


def move_preview(db, identities, project_id, expected_projects, include_children):
    from workbench.conversations.registry import get_conversation
    from workbench.issues.identity import assert_available, task_code

    target = get_project(db, project_id, writable=True)
    items = [get_conversation(db, identity) for identity in dict.fromkeys(identities)]
    selected = {i.id for i in items}
    roots = []
    for item in items:
        assert_available(db, item)
        if item.kind != "workspace":
            raise DomainError("project_workspace", "只能移动工作区任务")
        if item.id not in expected_projects or item.project_id != expected_projects[item.id]:
            raise Conflict("所选任务的归属已改变，请刷新")
        if any(a["id"] in selected for a in ancestor_chain(db, item)):
            continue
        issue = db.get(Issue, item.issue_id)
        parent_project = (
            db.scalar(
                select(Conversation.project_id).where(Conversation.issue_id == issue.parent_id)
            )
            if issue.parent_id
            else None
        )
        if issue.parent_id and parent_project != project_id:
            raise Conflict("请移动父任务及其子任务，或先解除当前任务的父任务关系")
        roots.append(item)
    ids = {r.issue_id for r in roots}
    while ids:
        more = set(db.scalars(select(Issue.id).where(Issue.parent_id.in_(ids))))
        if more <= ids:
            break
        ids |= more
    rows = list(
        db.scalars(
            select(Conversation).where(Conversation.issue_id.in_(ids)).order_by(Conversation.id)
        )
    )
    if len(rows) > len(roots) and not include_children:
        raise Conflict("所选任务包含子任务，请勾选整组移动")
    entries = []
    for row in rows:
        issue = db.get(Issue, row.issue_id)
        entries.append(
            {
                "id": row.id,
                "title": row.title,
                "task_code": task_code(issue),
                "project_id": row.project_id,
                "parent_issue_id": issue.parent_id,
                "archived": row.archived,
                "deleted_at": issue.deleted_at,
            }
        )
    return {
        "roots": [r.id for r in roots],
        "items": entries,
        "count": len(rows),
        "hash": fingerprint(
            {
                "items": entries,
                "target": project_id,
                "target_revision": target.revision if target else None,
            }
        ),
    }


def navigation(db, item):
    from workbench.conversations.views import describe_conversation

    children = (
        list(
            db.scalars(
                select(Conversation)
                .join(Issue, Issue.id == Conversation.issue_id)
                .where(Issue.parent_id == item.issue_id, Issue.deleted_at.is_(None))
                .order_by(Issue.task_number)
            )
        )
        if item.issue_id
        else []
    )
    from workbench.issues.models import IssueDependency

    dependencies = (
        list(
            db.scalars(
                select(Conversation)
                .join(IssueDependency, IssueDependency.source_id == Conversation.issue_id)
                .where(IssueDependency.target_id == item.issue_id)
            )
        )
        if item.issue_id
        else []
    )
    return {
        "project": describe_project(db, get_project(db, item.project_id))
        if item.project_id
        else None,
        "ancestors": ancestor_chain(db, item),
        "children": [describe_conversation(db, r) for r in children],
        "dependencies": [describe_conversation(db, r) for r in dependencies],
    }


def search_tasks(
    db,
    *,
    project_id=None,
    query="",
    archived=False,
    deleted=False,
    stage=None,
    owner=None,
    execution_status=None,
    sort="created",
    offset=0,
    limit=60,
):
    from workbench.conversations.views import describe_conversation

    statement = (
        select(Conversation)
        .join(Issue, Issue.id == Conversation.issue_id)
        .where(Conversation.kind == "workspace")
    )
    statement = statement.where(
        Issue.deleted_at.is_not(None) if deleted else Issue.deleted_at.is_(None)
    )
    if not deleted:
        statement = statement.where(Conversation.archived == archived)
    if project_id == "unassigned":
        statement = statement.where(Conversation.project_id.is_(None))
    elif project_id and project_id != "all":
        get_project(db, project_id)
        statement = statement.where(Conversation.project_id == project_id)
    if stage:
        statement = statement.where(Conversation.stage == stage)
    if owner:
        statement = statement.where(Conversation.owner_agent_id == owner)
    if execution_status:
        from workbench.conversations.models import ConversationExecution
        from workbench.runtime.models import IssueRun

        latest = (
            select(ConversationExecution.id)
            .where(
                ConversationExecution.conversation_id == Conversation.id,
                ConversationExecution.workflow_id.is_not(None),
            )
            .order_by(ConversationExecution.created_at.desc())
            .limit(1)
            .correlate(Conversation)
            .scalar_subquery()
        )
        execution_id = func.coalesce(Conversation.active_task_execution_id, latest)
        current_status = (
            select(IssueRun.status)
            .join(
                ConversationExecution, ConversationExecution.workflow_id == IssueRun.workflow_run_id
            )
            .where(ConversationExecution.id == execution_id)
            .limit(1)
            .correlate(Conversation)
            .scalar_subquery()
        )
        statement = statement.where(current_status == execution_status)
    if query.strip():
        text = query.strip()
        number = text.upper().removeprefix("MAC-")
        statement = statement.where(
            or_(
                Conversation.title.icontains(text, autoescape=True),
                Issue.task_number == int(number)
                if number.isdecimal() and len(number) <= 18
                else False,
            )
        )
    total = db.scalar(select(func.count()).select_from(statement.subquery()))
    order = Conversation.created_at
    if sort == "activity":
        from workbench.conversations.models import TaskTransition

        changed = (
            select(func.max(TaskTransition.created_at))
            .where(TaskTransition.conversation_id == Conversation.id)
            .correlate(Conversation)
            .scalar_subquery()
        )
        order = func.coalesce(changed, Conversation.created_at)
    rows = list(
        db.scalars(statement.order_by(order.desc(), Conversation.id).offset(offset).limit(limit))
    )
    # Ancestors are navigation context, not additional search matches or page members.
    ancestors = {}
    for row in rows:
        for ancestor in ancestor_chain(db, row):
            ancestors[ancestor["id"]] = ancestor
    return {
        "items": [describe_conversation(db, r) for r in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
        "ancestors": list(ancestors.values()),
    }
