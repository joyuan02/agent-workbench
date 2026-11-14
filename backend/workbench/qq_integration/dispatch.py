"""Translate authorized QQ requests into ordinary MAC work."""

from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion
from workbench.channels.service import snapshot_channel
from workbench.common import fingerprint
from workbench.config import Settings, get_settings
from workbench.conversations.models import Conversation, ConversationExecution
from workbench.conversations.registry import get_members
from workbench.conversations.schemas import TaskRequest
from workbench.conversations.service import submit_message
from workbench.conversations.task_plan import execution_run
from workbench.errors import DomainError
from workbench.framework.context_policy import ContextPolicy
from workbench.framework.graph import TaskStep
from workbench.framework.resolution import ExecutionOptions
from workbench.issues.service import lock_graph
from workbench.permissions.policy import is_protected
from workbench.project_workflows import actions, setup
from workbench.project_workflows.execution import nodes_for
from workbench.project_workflows.models import NodeRun, ProjectWorkflow, ProjectWorkflowRun
from workbench.project_workflows.schemas import RunPreview, RunStart
from workbench.resources.schemas import EnvironmentPolicy, ResearchPolicy, ScenarioPolicy
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.models import Artifact, RunStep

STATUS_NAMES = {
    "awaiting_input": "等待人工输入",
    "awaiting_review": "等待人工验收",
    "blocked": "受阻",
    "cancelled": "已取消",
    "cancelling": "正在取消",
    "cancel_requested": "正在取消",
    "changes_requested": "已退回修改",
    "completed": "已完成",
    "failed": "执行失败",
    "needs_attention": "需要处理",
    "partial": "部分完成",
    "paused": "已暂停",
    "pause_requested": "正在暂停",
    "pending": "等待上游",
    "queued": "等待执行",
    "running": "正在运行",
    "skipped": "已跳过",
    "succeeded": "已完成",
    "waiting_dependencies": "等待上游",
}

PREVIEW_ERROR_NAMES = {
    "input_not_ready": "有资料未就绪",
    "invalid_binding": "资料或步骤绑定失效",
    "role_binding_required": "有步骤缺少智能体",
    "permission_denied": "有步骤缺少功能权限",
    "distinct_roles": "互斥职责需绑定不同智能体",
    "environment_missing": "有步骤缺少隔离环境",
    "required_capability_unavailable": "有步骤的功能当前不可用",
}

HELP = (
    "MAC QQ 指令\n"
    "/组队 流程别名 — 预检\n"
    "/运行 流程别名 — 启动\n"
    "/进度 运行编号 — 查进度\n"
    "/查看 运行编号 — 查已交付步骤\n"
    "/问 问题 — 向已开放的专属机器人提问\n"
    "/结果 执行编号 — 取回自己发起的回复"
)


@dataclass(frozen=True)
class DispatchResult:
    text: str
    run_id: str | None = None
    execution_id: str | None = None
    conversation_id: str | None = None


def _notice(message: str, code: str = "qq_request_denied") -> DomainError:
    return DomainError(code, message, 403)


def _status(value: str) -> str:
    return STATUS_NAMES.get(value, "请在 MAC 中查看")


def _preview_summary(report: dict) -> str:
    if report["valid"]:
        return f"预检通过，共 {len(report['nodes'])} 个步骤。"
    reasons = {
        PREVIEW_ERROR_NAMES.get(error["code"], "还有未就绪的步骤") for error in report["errors"]
    }
    return "预检未通过 · " + "、".join(sorted(reasons)) + "。请在 MAC 查看详情。"


def _preview_team(session, workflow, binding, report):
    summary = _preview_summary(report)
    if not report["valid"]:
        return summary
    lines = [summary]
    speakers = binding.get("speakers", {})
    for role in workflow.definition.get("roles", [])[:8]:
        version_id = workflow.role_bindings.get(role["key"])
        version = session.get(AgentVersion, version_id) if version_id else None
        agent = session.get(Agent, version.agent_id) if version else None
        if agent:
            speaker = speakers.get(version_id)
            names = f"{role['label'][:40]} · {agent.name[:40]}"
            lines.append(f"{names} · 已绑定 {speaker[:35]}" if speaker else names)
    return "\n".join(lines)[:950]


def _workflow_request(session, binding, alias):
    if binding.get("mode") != "master":
        raise _notice("请向 MAC 主机器人发送此指令。")
    configured = binding.get("workflow_aliases", {}).get(alias)
    project_id = binding.get("project_id")
    workflow = (
        session.get(ProjectWorkflow, configured["workflow_id"])
        if configured and project_id
        else None
    )
    if not workflow or workflow.project_id != project_id:
        raise _notice("此处未开放该流程别名。")
    request = RunPreview(
        expected_revision=configured["revision"],
        static_bindings=configured.get("static_bindings", {}),
    )
    return workflow, request


def _start_workflow(session, binding, alias, request_key, settings, store):
    if not binding.get("allow_start"):
        raise _notice("你在当前 QQ 会话没有启动工作流的权限。")
    lock_graph(session)
    workflow, request = _workflow_request(session, binding, alias)

    def start():
        if workflow.draft_revision != request.expected_revision:
            raise _notice("工作流版本已更新。请在 MAC 更新 QQ 绑定后再启动。")
        report = actions.preview(session, workflow, request, settings, store)
        if not report["valid"]:
            raise _notice(_preview_summary(report))
        confirmed = RunStart(**request.model_dump(), preview_hash=report["preview_hash"])
        return actions.start(session, workflow, confirmed, settings, store)

    with session.begin_nested():
        result = setup.command(
            session, f"qq:start:{workflow.id}", request_key, request.model_dump(mode="json"), start
        )
    run_id = result["run_id"]
    return DispatchResult(
        f"工作流已启动。\n运行编号 {run_id}\n可发送 /进度 {run_id}", run_id=run_id
    )


def _run_status(session, binding, identity, *, deliveries):
    if identity not in (binding.get("owned_run_ids") or ()):
        raise _notice("未找到你在当前 QQ 会话发起的运行。")
    run = session.get(ProjectWorkflowRun, identity)
    if not run:
        raise _notice("未找到你在当前 QQ 会话发起的运行。")
    workflow = session.get(ProjectWorkflow, run.project_workflow_id)
    allowed_workflows = {
        entry["workflow_id"] for entry in binding.get("workflow_aliases", {}).values()
    }
    if (
        not workflow
        or workflow.project_id != binding.get("project_id")
        or workflow.id not in allowed_workflows
    ):
        raise _notice("未找到你在当前 QQ 会话发起的运行。")
    nodes = nodes_for(session, run)
    complete = sum(node.status == "succeeded" for node in nodes.values())
    lines = [f"{_status(run.status)} · 步骤 {complete}/{len(nodes)}"]
    if deliveries:
        count = sum(
            node.status == "succeeded" and bool(node.output_artifact_id) for node in nodes.values()
        )
        lines.append(f"已交付 {count} 项成果，正文在 MAC 中查看。")
    else:
        pending = [
            _status(node.status)
            for node in nodes.values()
            if node.status in ("awaiting_input", "awaiting_review", "blocked", "paused", "failed")
        ]
        if pending:
            lines.append("待处理 · " + "、".join(dict.fromkeys(pending)))
    return DispatchResult("\n".join(lines))


def _chat_conversation(session, binding, event):
    identity = binding.get("conversation_id")
    scope = event.get("chat_scope")
    group_allowed = (
        scope == "group" and binding.get("mode") == "agent" and binding.get("allow_chat")
    )
    direct_allowed = scope in ("private", "c2c") and binding.get("allow_chat", True)
    if not identity or not (group_allowed or direct_allowed):
        raise _notice("此处尚未开放 MAC 智能体对话。")
    item = session.get(Conversation, identity)
    if not item or item.kind != "private" or item.archived or item.project_id:
        raise _notice("MAC 智能体对话已停用，请联系管理员。")
    members = get_members(session, item.id)
    selected = (
        session.get(AgentVersion, binding["agent_version_id"])
        if binding.get("agent_version_id")
        else None
    )
    if not selected or len(members) != 1 or members[0].agent_version_id != selected.id:
        raise _notice("MAC 智能体对话绑定失效，请联系管理员。")
    return item, members[0], selected


def _require_chat_agent(session, item, member, selected):
    agent = session.get(Agent, selected.agent_id)
    if not agent or agent.deleted_at or agent.revision != selected.version:
        raise _notice("智能体版本已更新或停用，请在 MAC 确认 QQ 使用的版本。")
    if is_protected(session, agent.id):
        raise _notice("具备平台管理权限的智能体不能通过 QQ 执行对话。")
    model = selected.config["model"]
    channel_id = (
        item.run_settings.get("execution", {}).get("channel_id")
        or member.channel_id
        or (model.get("channel_id") if model["provider"] == "channel" else None)
    )
    provider = "channel" if channel_id else model["provider"]
    version = model.get("driver_version") if model["provider"] == provider else None
    if provider not in ("demo", "configured", "channel") or version not in (None, "1"):
        raise _notice("此智能体的运行时暂未开放 QQ 对话。")
    if channel_id:
        channel = snapshot_channel(session, channel_id)["effective_config"]
        if (channel["adapter_id"], channel["adapter_version"]) not in (
            ("native-text", "2"),
            ("native-media", "3"),
        ):
            raise _notice("此智能体的模型适配器暂未开放 QQ 对话。")


def _chat_message(session, binding, event, request_key, content, settings, store):
    lock_graph(session)
    item, member, selected = _chat_conversation(session, binding, event)
    _require_chat_agent(session, item, member, selected)
    policy = ContextPolicy(mode="strict", reference_ids=[], memory_entry_ids=[])
    request = TaskRequest(
        content=content,
        intent="independent",
        context_mode="independent",
        context_policy=policy,
        research=ResearchPolicy(mode="off"),
        environment=EnvironmentPolicy(max_commands=0),
        scenario=ScenarioPolicy(),
        execution=ExecutionOptions(capability_ids=[]),
        steps=[
            TaskStep(
                key="qq_reply",
                agent_id=selected.agent_id,
                instruction=content,
                context_policy=policy,
            )
        ],
    )
    with session.begin_nested():
        execution = submit_message(session, item, request, request_key, settings, store)
    return DispatchResult(
        f"已提交给智能体。\n可发送 /结果 {execution.id} 查看回复。",
        execution_id=execution.id,
        conversation_id=item.id,
    )


def _chat_result(session, binding, event, identity, store):
    if identity not in (binding.get("owned_execution_ids") or ()):
        raise _notice("未找到你在当前 QQ 会话提交的消息。")
    item, _, _ = _chat_conversation(session, binding, event)
    execution = session.get(ConversationExecution, identity)
    if not execution or execution.conversation_id != item.id:
        raise _notice("未找到你在当前 QQ 会话提交的消息。")
    run = execution_run(session, execution)
    status = run.status if run else execution.status
    if not run or status != "succeeded":
        return DispatchResult(_status(status))
    artifact = session.scalar(
        select(Artifact)
        .join(RunStep, RunStep.id == Artifact.producer_step_id)
        .where(
            Artifact.issue_run_id == run.id,
            Artifact.is_current.is_(True),
            RunStep.key == "qq_reply",
            RunStep.status == "succeeded",
        )
    )
    if not artifact or artifact.validation.get("delivery_status") != "submitted":
        return DispatchResult("执行已结束，暂未交付正文。请在 MAC 查看详情。")
    content = store.read(artifact)
    if len(content) > 650:
        content = content[:650] + "\n……完整回复请在 MAC 中查看。"
    return DispatchResult(content)


def publication_context(
    session: Session, *, project_id: str, run_id: str, node_key: str, agent_version_id: str | None
) -> None:
    """Require a delivered workflow output from the requested account's frozen actor."""
    run = session.get(ProjectWorkflowRun, run_id)
    workflow = session.get(ProjectWorkflow, run.project_workflow_id) if run else None
    if not workflow or workflow.project_id != project_id:
        raise _notice("该运行不属于绑定的项目。")
    node = session.scalar(select(NodeRun).filter_by(run_id=run_id, node_key=node_key))
    actor = (run.snapshot.get("nodes", {}).get(node_key) or {}).get("actor")
    if agent_version_id and (not actor or actor.get("agent_version_id") != agent_version_id):
        raise _notice("该步骤没有由此 QQ 机器人绑定的智能体版本交付。")
    artifact = (
        session.get(Artifact, node.output_artifact_id) if node and node.output_artifact_id else None
    )
    execution = (
        session.get(ConversationExecution, node.execution_id)
        if node and node.execution_id
        else None
    )
    runtime = execution_run(session, execution)
    step = session.get(RunStep, artifact.producer_step_id) if artifact else None
    if (
        not node
        or node.status != "succeeded"
        or not artifact
        or not runtime
        or artifact.issue_run_id != runtime.id
        or not step
        or step.key != node_key
        or step.status != "succeeded"
        or artifact.validation.get("delivery_status") != "submitted"
    ):
        raise _notice("该步骤尚未交付可发布的正式成果。")


def execute_command(
    session: Session,
    *,
    binding: dict,
    event: dict,
    request_key: str,
    settings: Settings | None = None,
    store: ArtifactStore | None = None,
) -> DispatchResult:
    """Use authenticated QQ grants supplied by the caller; all writes join its transaction."""
    content = (event.get("content") or "").strip()
    if not content:
        return DispatchResult(HELP)
    command, *arguments = content.split(maxsplit=1)
    alias = arguments[0] if arguments else ""
    if command in ("/帮助", "/help"):
        return DispatchResult(HELP)
    if command.startswith("/") and not alias:
        return DispatchResult(HELP)
    if command == "/进度" or command == "/查看":
        try:
            return _run_status(session, binding, alias, deliveries=command == "/查看")
        except DomainError as exc:
            return DispatchResult(exc.message)
    if len(content) > 10000:
        return DispatchResult("请输入 1 至 10000 字的文本。")
    settings = settings or get_settings()
    store = store or ArtifactStore(settings.resolved_artifact_dir())
    mac_key = "qq:" + fingerprint(request_key)
    try:
        if command == "/组队":
            workflow, request = _workflow_request(session, binding, alias)
            if workflow.draft_revision != request.expected_revision:
                raise _notice("工作流版本已更新。请在 MAC 更新 QQ 绑定后再预检。")
            report = actions.preview(session, workflow, request, settings, store)
            return DispatchResult(_preview_team(session, workflow, binding, report))
        if command == "/运行":
            return _start_workflow(session, binding, alias, mac_key, settings, store)
        if command == "/结果":
            return _chat_result(session, binding, event, alias, store)
        if command == "/问":
            return _chat_message(session, binding, event, mac_key, alias, settings, store)
        if command.startswith("/") or event.get("chat_scope") == "group":
            return DispatchResult(HELP)
        return _chat_message(session, binding, event, mac_key, content, settings, store)
    except DomainError as exc:
        return DispatchResult(exc.message)
    except (ValidationError, KeyError):
        return DispatchResult("此 QQ 绑定的配置不完整，请在 MAC 中检查。")
