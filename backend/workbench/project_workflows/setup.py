from sqlalchemy import func, select

from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import latest_version
from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.conversations.registry import add_member, create_conversation, get_members
from workbench.conversations.schemas import ConversationCreate, MemberCreate
from workbench.errors import Conflict, NotFound
from workbench.issues.models import Issue, IssueDependency
from workbench.project_workflows.definition import BUILTIN_DEFINITION, indexed, validate_definition
from workbench.project_workflows.models import (
    ProjectWorkflow,
    WorkflowCommand,
    WorkflowTemplate,
    WorkflowTemplateVersion,
)
from workbench.project_workflows.schemas import Definition
from workbench.projects.service import get_project


def get(db, model, identity):
    row = db.get(model, identity) if identity else None
    if row is None:
        raise NotFound("工作流记录")
    return row


def command(db, scope, key, payload, apply):
    digest = fingerprint(payload)
    prior = db.scalar(select(WorkflowCommand).filter_by(scope_id=scope, request_key=key))
    if prior:
        if prior.request_hash != digest:
            raise Conflict("同一个操作标识对应的请求内容已变化")
        return prior.result
    result = apply()
    db.add(WorkflowCommand(scope_id=scope, request_key=key, request_hash=digest, result=result))
    db.flush()
    return result


def revision(row, expected, field="revision"):
    if getattr(row, field) != expected:
        raise Conflict("记录已更新，请刷新后重试")


def publish(db, row):
    definition = Definition.model_validate(row.draft_definition)
    validate_definition(definition)
    digest = fingerprint(row.draft_definition)
    latest = db.scalar(
        select(WorkflowTemplateVersion)
        .filter_by(template_id=row.id)
        .order_by(WorkflowTemplateVersion.version.desc())
        .limit(1)
    )
    if latest and latest.definition_hash == digest:
        return latest
    version = WorkflowTemplateVersion(
        template_id=row.id,
        version=latest.version + 1 if latest else 1,
        definition=row.draft_definition,
        definition_hash=digest,
    )
    db.add(version)
    db.flush()
    return version


def seed_builtin(db):
    if db.scalar(
        select(func.count()).select_from(WorkflowTemplate).filter_by(builtin_key="proposal-review")
    ):
        return
    from workbench.issues.service import lock_graph

    lock_graph(db)
    if db.scalar(select(WorkflowTemplate.id).filter_by(builtin_key="proposal-review")):
        return
    template = WorkflowTemplate(
        title="方案评审",
        builtin_key="proposal-review",
        draft_definition=BUILTIN_DEFINITION.model_dump(mode="json"),
    )
    db.add(template)
    db.flush()
    publish(db, template)


def task(db, project_id, identity):
    item = get(db, Conversation, identity)
    issue = db.get(Issue, item.issue_id) if item.issue_id else None
    if (
        item.kind != "workspace"
        or item.project_id != project_id
        or item.archived
        or not issue
        or issue.deleted_at
    ):
        raise Conflict("请选择同项目内可用的工作区任务")
    return item


def agent_version(db, identity):
    version = get(db, AgentVersion, identity)
    agent = db.get(Agent, version.agent_id)
    if not agent or agent.deleted_at:
        raise Conflict("已绑定的智能体不可用")
    return version


def imported(db, parent):
    children = list(
        db.scalars(
            select(Conversation)
            .join(Issue, Issue.id == Conversation.issue_id)
            .where(
                Issue.parent_id == parent.issue_id,
                Issue.deleted_at.is_(None),
                Conversation.archived.is_(False),
                Conversation.project_id == parent.project_id,
            )
            .order_by(Issue.task_number)
        )
    )
    issue_keys = {item.issue_id: f"step{n}" for n, item in enumerate(children, 1)}
    roles, nodes, mapping, bindings, dependencies = [], [], {}, {}, {}
    if children:
        for edge in db.scalars(
            select(IssueDependency).where(IssueDependency.target_id.in_(issue_keys))
        ):
            if edge.source_id in issue_keys:
                dependencies.setdefault(edge.target_id, []).append(issue_keys[edge.source_id])
    for item in children:
        key = issue_keys[item.issue_id]
        mapping[key] = item.id
        roles.append({"key": key, "label": item.title})
        member = next(
            (
                m
                for m in get_members(db, item.id)
                if db.get(AgentVersion, m.agent_version_id).agent_id == item.owner_agent_id
            ),
            None,
        )
        if member:
            bindings[key] = latest_version(db, member.agent_version_id).id
        nodes.append(
            {
                "key": key,
                "kind": "agent",
                "title": item.title,
                "role_key": key,
                "instruction": item.description or item.title,
                "output_key": "report",
                "depends_on": sorted(dependencies.get(item.issue_id, [])),
            }
        )
    return Definition.model_validate({"roles": roles, "nodes": nodes}), mapping, bindings


def setup_preview(db, project_id, data):
    project = get_project(db, project_id, writable=True)
    parent = (
        task(db, project_id, data.parent_conversation_id) if data.parent_conversation_id else None
    )
    template = (
        get(db, WorkflowTemplateVersion, data.template_version_id)
        if data.mode == "template"
        else None
    )
    definition = data.definition or Definition()
    mapping, roles = {}, {}
    if template:
        definition = Definition.model_validate(template.definition)
    if data.mode == "import":
        imported_definition, mapping, roles = imported(db, parent)
        definition = data.definition or imported_definition
    mapping.update(data.mapping)
    roles.update(data.role_bindings)
    raw = definition.model_dump(mode="json")
    nodes = indexed(definition.nodes)
    roles = {key: value for key, value in roles.items() if key in indexed(definition.roles)}
    mapping = {key: value for key, value in mapping.items() if key in nodes}
    if len(set(mapping.values())) != len(mapping):
        raise Conflict("一个任务只能对应一个步骤")
    planned = []
    for node in nodes.values():
        item = task(db, project_id, mapping[node.key]) if node.key in mapping else None
        version = agent_version(db, roles[node.role_key]) if node.role_key in roles else None
        member = member_for(db, item, version) if item and version else None
        planned.append(
            {
                "key": node.key,
                "title": node.title,
                "conversation_id": item.id if item else None,
                "revision": item.revision if item else None,
                "member_id": member.id if member else None,
                "add_member": bool(version and not member),
                "agent_version_id": version.id if version else None,
            }
        )
    result = {
        "definition": raw,
        "mapping": mapping,
        "role_bindings": roles,
        "tasks": planned,
        "parent_revision": parent.revision if parent else None,
        "project_revision": project.revision,
        "template_version_id": template.id if template else None,
    }
    return {
        **result,
        "preview_hash": fingerprint(
            {"setup": data.model_dump(mode="json", exclude={"preview_hash"}), **result}
        ),
    }


def member_for(db, item, version):
    return next(
        (
            m
            for m in get_members(db, item.id)
            if db.get(AgentVersion, m.agent_version_id).agent_id == version.agent_id
        ),
        None,
    )


def materialize(db, project_id, parent, definition, mapping, role_bindings):
    nodes = indexed(definition.nodes)
    if set(mapping) - nodes.keys() or len(set(mapping.values())) != len(mapping):
        raise Conflict("步骤任务映射无效或重复")
    if parent and parent.id in mapping.values():
        raise Conflict("流程的父任务不能同时是节点")
    if set(role_bindings) - indexed(definition.roles).keys():
        raise Conflict("角色绑定引用了未定义职责")
    versions = {key: agent_version(db, version_id) for key, version_id in role_bindings.items()}
    return_mapping = {}
    for node in nodes.values():
        item = (
            task(db, project_id, mapping[node.key])
            if node.key in mapping
            else create_conversation(
                db,
                ConversationCreate(
                    project_id=project_id,
                    parent_issue_id=parent.issue_id if parent else None,
                    title=node.title,
                    description=node.instruction,
                ),
            )
        )
        version = versions.get(node.role_key) if node.kind == "agent" else None
        member = member_for(db, item, version) if version else None
        if version and not member:
            from workbench.project_workflows.reservations import assert_free

            assert_free(db, item.id)
            occupied_aliases = {m.alias for m in get_members(db, item.id, active=False)}
            name = db.get(Agent, version.agent_id).name
            alias = (
                name if name not in occupied_aliases else name[:75] + " · " + version.agent_id[:8]
            )
            member = add_member(db, item, MemberCreate(agent_version_id=version.id, alias=alias))
        return_mapping[node.key] = {
            "conversation_id": item.id,
            "member_id": member.id if member else None,
        }
    return return_mapping


def create(db, project_id, data):
    preview = setup_preview(db, project_id, data)
    if data.mode != "empty" and data.preview_hash != preview["preview_hash"]:
        raise Conflict("创建预览已变化，请重新预览")
    parent = (
        task(db, project_id, data.parent_conversation_id) if data.parent_conversation_id else None
    )
    if not parent and preview["definition"]["nodes"]:
        parent = create_conversation(
            db, ConversationCreate(project_id=project_id, title=data.title)
        )
    definition = Definition.model_validate(preview["definition"])
    row = ProjectWorkflow(
        project_id=project_id,
        title=data.title,
        parent_conversation_id=parent.id if parent else None,
        template_version_id=preview["template_version_id"],
        definition=preview["definition"],
        mapping=materialize(
            db, project_id, parent, definition, preview["mapping"], preview["role_bindings"]
        ),
        role_bindings=preview["role_bindings"],
    )
    db.add(row)
    db.flush()
    return row
