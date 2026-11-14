"""Conversation edits and members that follow their library role."""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import latest_version
from workbench.channels.models import Channel
from workbench.conversations.models import Conversation, ConversationMember
from workbench.conversations.schemas import (
    ConversationCreate,
    ConversationUpdate,
    MemberCreate,
    MemberUpdate,
)
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.models import Issue, IssueDependency
from workbench.issues.schemas import IssueConfig, IssueCreate, IssueUpdate
from workbench.issues.service import create_issue, get_revision, lock_graph, update_issue
from workbench.policies import MAX_MEMBERS


def get_conversation(session: Session, conversation_id: str) -> Conversation:
    item = session.get(Conversation, conversation_id)
    if item is None:
        raise NotFound("工作区或私聊")
    return item


def get_members(session: Session, conversation_id: str, active=True) -> list[ConversationMember]:
    query = select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)
    if active:
        query = query.where(ConversationMember.active.is_(True))
    return list(session.scalars(query.order_by(ConversationMember.alias, ConversationMember.id)))


def describe_member(session: Session, item: ConversationMember) -> dict:
    version = latest_version(session, item.agent_version_id)
    agent = session.get(Agent, version.agent_id)
    return {
        "id": item.id,
        "agent_version_id": version.id,
        "agent_id": agent.id,
        "agent_name": agent.name,
        "alias": item.alias,
        "instructions": item.instructions,
        "instruction_mentions": item.instruction_mentions,
        "channel_id": item.channel_id,
        "active": item.active,
        "version": version.version,
        "follows_latest": True,
        "model": version.config["model"],
    }


def validate_member(session: Session, data: MemberCreate) -> str:
    version = session.get(AgentVersion, data.agent_version_id)
    if version is None or session.get(Agent, version.agent_id).deleted_at is not None:
        raise NotFound("智能体版本（可能已删除）")
    if data.channel_id and session.get(Channel, data.channel_id) is None:
        raise NotFound("运行时")
    from workbench.conversations.mentions import validate_mentions

    validate_mentions(data.instructions, [m.model_dump() for m in data.instruction_mentions])
    alias = data.alias.strip() or session.get(Agent, version.agent_id).name
    if "@" in alias or not alias.strip():
        raise DomainError("alias", "成员别名不能为空或包含 @")
    return alias


def add_member(session: Session, item: Conversation, data: MemberCreate) -> ConversationMember:
    lock_graph(session)
    session.refresh(item)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, item.id)
    members = get_members(session, item.id)
    if item.kind == "private" and members:
        raise Conflict("私聊只包含一个智能体")
    if len(members) >= MAX_MEMBERS:
        raise DomainError("member_limit", "最多添加 12 名成员")
    alias = validate_member(session, data)
    existing = session.scalar(
        select(ConversationMember).where(
            ConversationMember.conversation_id == item.id, ConversationMember.alias == alias
        )
    )
    if existing:
        if existing.active:
            raise Conflict("成员别名已存在，请设置不同别名")
        for key, value in data.model_dump().items():
            setattr(existing, key, alias if key == "alias" else value)
        existing.active = True
        item.revision += 1
        return existing
    member = ConversationMember(
        conversation_id=item.id, **{**data.model_dump(), "alias": validate_member(session, data)}
    )
    session.add(member)
    item.revision += 1
    session.flush()
    return member


def update_member(
    session: Session, item: Conversation, member_id: str, data: MemberUpdate
) -> ConversationMember:
    lock_graph(session)
    session.refresh(item)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, item.id)
    member = session.get(ConversationMember, member_id)
    if member is None or member.conversation_id != item.id:
        raise NotFound("成员")
    if item.revision != data.expected_revision:
        raise Conflict("成员配置已变化，请刷新")
    if item.kind == "private" and not data.active:
        raise Conflict("私聊需保留一个成员")
    alias = validate_member(session, data)
    for key, value in data.model_dump(exclude={"expected_revision"}).items():
        setattr(member, key, alias if key == "alias" else value)
    item.revision += 1
    session.flush()
    return member


def create_conversation(session: Session, data: ConversationCreate) -> Conversation:
    lock_graph(session)
    validate_task_fields(session, data)
    from workbench.projects.service import validate_membership

    project_id = validate_membership(session, data)
    issue = None
    if data.kind == "workspace":
        issue = create_issue(
            session,
            IssueCreate(
                title=data.title,
                parent_id=data.parent_issue_id,
                config=IssueConfig(goal=data.description or data.title),
            ),
        )
    item = Conversation(
        project_id=project_id,
        use_project_background=data.use_project_background,
        kind=data.kind,
        issue_id=issue["id"] if issue else None,
        title=data.title,
        description=data.description,
        owner_agent_id=data.owner_agent_id,
        description_mentions=[m.model_dump() for m in data.description_mentions],
        run_settings={
            **data.run_settings.model_dump(),
            **(
                {
                    "context_policy": {
                        "mode": "shared",
                        "reference_ids": None,
                        "memory_entry_ids": None,
                    }
                }
                if data.kind == "private"
                and "context_policy" not in data.run_settings.model_fields_set
                else {}
            ),
        },
        stage="running" if data.kind == "private" else "prepare",
    )
    session.add(item)
    session.flush()
    for member in data.members:
        add_member(session, item, member)
    if item.owner_agent_id:
        ensure_owner_member(session, item)
    elif data.members:
        item.owner_agent_id = session.get(AgentVersion, data.members[0].agent_version_id).agent_id
    return item


def update_conversation(session: Session, item: Conversation, data: ConversationUpdate) -> None:
    lock_graph(session)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    from workbench.project_workflows.reservations import assert_free

    assert_free(session, item.id)
    validate_task_fields(session, data)
    from workbench.projects.service import validate_membership

    project_id = validate_membership(session, data, item)
    changed = session.execute(
        update(Conversation)
        .where(Conversation.id == item.id, Conversation.revision == data.expected_revision)
        .values(
            project_id=project_id,
            **(
                {"use_project_background": data.use_project_background}
                if data.use_project_background is not None
                else {}
            ),
            title=data.title,
            description=data.description,
            archived=data.archived,
            **(
                {"owner_agent_id": data.owner_agent_id}
                if "owner_agent_id" in data.model_fields_set
                else {}
            ),
            **(
                {"description_mentions": [m.model_dump() for m in data.description_mentions]}
                if "description_mentions" in data.model_fields_set
                else {"description_mentions": []}
                if data.description != item.description
                else {}
            ),
            **(
                {"run_settings": data.run_settings.model_dump()}
                if "run_settings" in data.model_fields_set
                else {}
            ),
            revision=data.expected_revision + 1,
        )
        .execution_options(synchronize_session=False)
    )
    if changed.rowcount != 1:
        raise Conflict("工作区已变化，请刷新")
    if item.issue_id:
        issue = session.get(Issue, item.issue_id)
        config = dict(get_revision(session, issue).config)
        config["goal"] = data.description or data.title
        update_issue(
            session,
            issue.id,
            IssueUpdate(
                title=data.title,
                parent_id=data.parent_issue_id,
                expected_revision=issue.revision,
                config=IssueConfig(**config),
                dependency_ids=list(
                    session.scalars(
                        select(IssueDependency.source_id).where(
                            IssueDependency.target_id == issue.id
                        )
                    )
                ),
            ),
        )
    session.refresh(item)
    from workbench.issues.identity import assert_available

    assert_available(session, item)
    if item.owner_agent_id:
        ensure_owner_member(session, item)


def import_existing_issues(session: Session) -> None:
    """Idempotent wrappers retain original IDs, configs, artifacts and run history."""
    lock_graph(session)
    known = set(session.scalars(select(Conversation.issue_id)))
    for issue in session.scalars(select(Issue).order_by(Issue.created_at)):
        if issue.id in known:
            continue
        item = Conversation(
            kind="workspace",
            project_id=session.scalar(
                select(Conversation.project_id).where(Conversation.issue_id == issue.parent_id)
            )
            if issue.parent_id
            else None,
            issue_id=issue.id,
            title=issue.title,
            description=get_revision(session, issue).config["goal"],
            created_at=issue.created_at,
        )
        session.add(item)
        session.flush()
        for member in get_revision(session, issue).config["participants"]:
            version = session.get(AgentVersion, member["agent_version_id"])
            if session.get(Agent, version.agent_id).deleted_at is not None:
                continue
            name = session.get(Agent, version.agent_id).name
            aliases = {m.alias for m in get_members(session, item.id)}
            alias = name if name not in aliases else f"{name} ({member['slot']})"
            if issue.deleted_at is not None:
                # Bootstrap a read-only wrapper without using the live-task write API.
                # Preserved memberships become usable only after an explicit restore.
                session.add(
                    ConversationMember(
                        conversation_id=item.id,
                        agent_version_id=version.id,
                        alias=alias,
                        instructions=member.get("responsibility", ""),
                    )
                )
                item.revision += 1
            else:
                add_member(
                    session,
                    item,
                    MemberCreate(
                        agent_version_id=version.id,
                        alias=alias,
                        instructions=member.get("responsibility", ""),
                    ),
                )


def validate_task_fields(session, data):
    from workbench.conversations.mentions import validate_mentions
    from workbench.conversations.routing import require_agent

    validate_mentions(data.description, [m.model_dump() for m in data.description_mentions])
    require_agent(session, data.owner_agent_id)
    for agent_id in data.run_settings.delegate_agent_ids:
        require_agent(session, agent_id)


def ensure_owner_member(session, item):
    from workbench.conversations.routing import require_agent

    version = require_agent(session, item.owner_agent_id)
    existing = next(
        (
            m
            for m in get_members(session, item.id)
            if session.get(AgentVersion, m.agent_version_id).agent_id == item.owner_agent_id
        ),
        None,
    )
    if existing:
        return existing
    return add_member(session, item, MemberCreate(agent_version_id=version.id))
