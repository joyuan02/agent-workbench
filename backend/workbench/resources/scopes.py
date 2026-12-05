"""Target grants never follow an agent into its other conversations."""

from sqlalchemy import select

from workbench.common import now
from workbench.conversations.models import Conversation, ConversationMember
from workbench.errors import DomainError
from workbench.issues.identity import deleted_task
from workbench.resources.models import DiagnosticCase


def active_case(session, identity, source_id, *, revision=None, agent_id=None):
    case = session.get(DiagnosticCase, identity)
    if not case or case.source_conversation_id != source_id:
        raise DomainError("case_scope", "诊断授权不属于本次私聊", 403)
    target = session.get(Conversation, case.target_conversation_id)
    if case.revoked_at or case.expires_at <= now() or not target or deleted_task(session, target):
        raise DomainError("case_expired", "诊断授权已过期、撤销或目标已删除", 403)
    if revision is not None and case.revision != revision:
        raise DomainError("case_changed", "诊断范围已变化，请发起新执行", 403)
    if agent_id and case.agent_id != agent_id:
        raise DomainError("case_agent", "诊断授权不属于当前智能体", 403)
    return case


def freeze_cases(session, item, identities):
    from workbench.catalog.models import AgentVersion

    if identities and item.kind != "private":
        raise DomainError("case_private", "诊断入口使用独立私聊")
    members = session.scalars(
        select(ConversationMember).where(
            ConversationMember.conversation_id == item.id, ConversationMember.active.is_(True)
        )
    )
    agents = {session.get(AgentVersion, m.agent_version_id).agent_id for m in members}
    result = []
    for identity in dict.fromkeys(identities):
        c = active_case(session, identity, item.id)
        if c.agent_id not in agents:
            raise DomainError("case_agent", "当前成员不在诊断授权中", 403)
        result.append(
            {
                "id": c.id,
                "revision": c.revision,
                "target_conversation_id": c.target_conversation_id,
                "target_run_id": c.target_run_id,
                "expires_at": c.expires_at,
                "categories": c.categories,
                "actions": c.actions,
                "allow_egress": c.allow_egress,
            }
        )
    return result


def check_cases(session, run, agent_id=None):
    return [
        active_case(
            session, s["id"], run.conversation_id, revision=s["revision"], agent_id=agent_id
        )
        for s in run.manifest.get("inputs", {}).get("cases", [])
    ]


def message_visible(session, message, source_id, selected_cases):
    source = session.get(Conversation, message.conversation_id) if message.conversation_id else None
    if source and deleted_task(session, source):
        return False
    if not set(message.case_ids or []).issubset(selected_cases):
        return False
    try:
        for identity in message.case_ids or []:
            active_case(session, identity, source_id)
    except DomainError:
        return False
    return True


def require_message(session, message, source_id, selected_cases):
    if not message_visible(session, message, source_id, selected_cases):
        raise DomainError(
            "source_grant_required", "引用含诊断资料，需关联本次私聊仍有效的授权", 403
        )


def check_sources(session, run):
    from workbench.runtime.models import Artifact, IssueRun

    inputs = run.manifest.get("inputs", {})
    review = inputs.get("independent_review")
    expected_project = inputs.get("project_workflow_project_id")
    reused = inputs.get("workflow_reused_node_ids")
    if reused:
        from workbench.project_workflows.reuse_guard import guard_reused_nodes

        guard_reused_nodes(session, expected_project, reused)
    if review:
        expected_project = review["project_id"]
        child = session.get(Conversation, run.conversation_id)
        if not child or child.project_id != expected_project:
            raise DomainError("input_scope_denied", "复核任务已移出原项目范围", 403)
    sources = set()
    for reference in inputs.get("references", []):
        if reference.get("conversation_id"):
            sources.add(reference["conversation_id"])
    for identity in run.bound_input_ids or []:
        artifact = session.get(Artifact, identity)
        source_run = session.get(IssueRun, artifact.issue_run_id) if artifact else None
        if source_run and source_run.conversation_id:
            sources.add(source_run.conversation_id)
    for identity in sources:
        item = session.get(Conversation, identity)
        if not item or deleted_task(session, item):
            raise DomainError("source_deleted", "本次引用的来源任务已删除，结果不再发布", 403)
        if (review or expected_project) and item.project_id != expected_project:
            raise DomainError("input_scope_denied", "本次引用的来源已移出原项目范围", 403)


def freeze_resources(session, item, data):
    from workbench.resources.connections import freeze
    from workbench.resources.schemas import EnvironmentPolicy, ResearchPolicy, ScenarioPolicy
    from workbench.simulation.sessions import freeze_scenario

    research = data.research or ResearchPolicy.model_validate(item.run_settings.get("research", {}))
    environment = data.environment or EnvironmentPolicy.model_validate(
        item.run_settings.get("environment", {})
    )
    if research.historical and research.mode != "off":
        raise DomainError("historical_network", "历史冻结模式不允许实时扩展检索")
    result = {
        "scenario": freeze_scenario(
            session,
            data.scenario or ScenarioPolicy.model_validate(item.run_settings.get("scenario", {})),
        ),
        "cases": freeze_cases(session, item, data.case_ids),
        "research": research.model_dump(),
        "research_policy_version": 2,
        "environment": environment.model_dump(),
    }
    if research.mode != "off":
        if not research.connection_id:
            raise DomainError(
                "research_connection_required",
                "已允许联网，但尚未选择联网服务。请在会话编辑的“联网服务”中选择连接后保存。",
            )
        result["research_connection"] = freeze(session, research.connection_id, "research")
    if environment.connection_id:
        result["environment_connection"] = freeze(session, environment.connection_id, "environment")
    return result
