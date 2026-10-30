from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion
from workbench.common import new_id
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.models import GraphRevision, Issue, IssueDependency, IssueRevision
from workbench.issues.schemas import IssueCreate, IssueUpdate
from workbench.runtime.models import Artifact


def lock_graph(session: Session) -> None:
    """Serialize graph edits and snapshot assembly in SQLite and PostgreSQL."""
    changed = session.execute(
        update(GraphRevision)
        .where(GraphRevision.id == 1)
        .values(revision=GraphRevision.revision + 1)
    )
    if changed.rowcount != 1:
        raise Conflict("缺少图版本记录，请先执行数据库迁移")


def assert_acyclic(graph: dict[str, list[str]]) -> None:
    visited: set[str] = set()
    stack: set[str] = set()

    def visit(node: str):
        if node in stack:
            raise DomainError("cycle", "Issue 依赖不能成环")
        if node in visited:
            return
        stack.add(node)
        for dependency in graph.get(node, []):
            visit(dependency)
        stack.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)


def dependency_graph(session: Session) -> dict[str, list[str]]:
    graph: dict[str, list[str]] = {}
    for edge in session.scalars(select(IssueDependency)):
        graph.setdefault(edge.target_id, []).append(edge.source_id)
    return graph


def validate_issue(session: Session, data: IssueCreate, issue_id: str) -> None:
    cursor = data.parent_id
    seen = {issue_id}
    while cursor is not None:
        if cursor in seen:
            raise DomainError("parent_cycle", "父子关系不能成环")
        seen.add(cursor)
        parent = session.get(Issue, cursor)
        if parent is None or parent.deleted_at is not None:
            raise NotFound("父 Issue")
        cursor = parent.parent_id
    if len(data.dependency_ids) != len(set(data.dependency_ids)):
        raise DomainError("duplicate_dependency", "上游依赖不能重复")
    for source_id in data.dependency_ids:
        if source_id == issue_id:
            raise DomainError("cycle", "Issue 不能依赖自己")
        source = session.get(Issue, source_id)
        if source is None or source.deleted_at is not None:
            raise NotFound("上游 Issue")
    graph = dependency_graph(session)
    graph[issue_id] = data.dependency_ids
    assert_acyclic(graph)
    for participant in data.config.participants:
        version = session.get(AgentVersion, participant.agent_version_id)
        if version is None or session.get(Agent, version.agent_id).deleted_at is not None:
            raise NotFound("智能体配置版本（可能已删除）")
    for artifact_id in data.config.input_artifact_ids:
        if session.get(Artifact, artifact_id) is None:
            raise NotFound("输入成果")


def get_revision(session: Session, issue: Issue) -> IssueRevision:
    revision = session.scalar(
        select(IssueRevision).where(
            IssueRevision.issue_id == issue.id, IssueRevision.version == issue.revision
        )
    )
    if revision is None:
        raise Conflict("Issue 缺少当前修订")
    return revision


def describe_issue(session: Session, issue: Issue) -> dict:
    from workbench.issues.identity import task_code

    return {
        "id": issue.id,
        "task_code": task_code(issue),
        "deleted_at": issue.deleted_at,
        "title": issue.title,
        "parent_id": issue.parent_id,
        "revision": issue.revision,
        "revision_id": get_revision(session, issue).id,
        "config": get_revision(session, issue).config,
        "dependency_ids": list(
            session.scalars(
                select(IssueDependency.source_id).where(IssueDependency.target_id == issue.id)
            )
        ),
        "created_at": issue.created_at,
    }


def create_issue(session: Session, data: IssueCreate) -> dict:
    lock_graph(session)
    issue_id = new_id()
    validate_issue(session, data, issue_id)
    from workbench.issues.identity import allocate_number

    issue = Issue(
        id=issue_id,
        title=data.title,
        parent_id=data.parent_id,
        task_number=allocate_number(session),
    )
    session.add(issue)
    session.flush()
    save_revision(session, issue, data)
    return describe_issue(session, issue)


def save_revision(session: Session, issue: Issue, data: IssueCreate) -> None:
    session.add(
        IssueRevision(issue_id=issue.id, version=issue.revision, config=data.config.model_dump())
    )
    session.execute(delete(IssueDependency).where(IssueDependency.target_id == issue.id))
    for source_id in data.dependency_ids:
        session.add(IssueDependency(source_id=source_id, target_id=issue.id, output_slot="result"))
    session.flush()


def update_issue(session: Session, issue_id: str, data: IssueUpdate) -> dict:
    lock_graph(session)
    issue = session.get(Issue, issue_id)
    if issue is None or issue.deleted_at is not None:
        raise NotFound("Issue")
    validate_issue(session, data, issue_id)
    from workbench.conversations.models import Conversation

    owner = session.execute(
        select(Conversation.id, Conversation.project_id).where(Conversation.issue_id == issue_id)
    ).first()
    parent = (
        session.execute(
            select(Conversation.id, Conversation.project_id).where(
                Conversation.issue_id == data.parent_id
            )
        ).first()
        if data.parent_id
        else None
    )
    if owner and parent and owner.project_id != parent.project_id:
        raise Conflict("父子任务应归属同一项目，请先调整归属")
    changed = session.execute(
        update(Issue)
        .where(Issue.id == issue_id, Issue.revision == data.expected_revision)
        .values(title=data.title, parent_id=data.parent_id, revision=data.expected_revision + 1)
    )
    if changed.rowcount != 1:
        raise Conflict("Issue 已被修改，请刷新后重试")
    session.refresh(issue)
    save_revision(session, issue, data)
    return describe_issue(session, issue)


def background_snapshot(session: Session, issue: Issue) -> list[dict]:
    """Parentage contributes fixed background only, never sibling transcripts."""
    chain: list[dict] = []
    cursor = issue.parent_id
    while cursor:
        parent = session.get(Issue, cursor)
        if parent is None or parent.deleted_at is not None:
            raise NotFound("父 Issue（可能已删除）")
        revision = get_revision(session, parent)
        chain.append(
            {
                "issue_id": parent.id,
                "title": parent.title,
                "revision_id": revision.id,
                "goal": revision.config["goal"],
                "background": revision.config["background"],
                "constraints": revision.config["constraints"],
            }
        )
        cursor = parent.parent_id
    return list(reversed(chain))
