"""Explain existing features without granting access or probing external services."""

from pydantic import Field
from sqlalchemy import select

from workbench.capabilities.registry import capabilities
from workbench.capabilities.service import (
    configured_provider,
    enabled,
    list_capabilities,
    live_check,
    selected_snapshot,
)
from workbench.common import StrictModel, now
from workbench.conversations.models import Conversation
from workbench.errors import DomainError, NotFound
from workbench.permissions.policy import actor_for
from workbench.resources.connections import freeze
from workbench.resources.diagnostics import bound_case
from workbench.resources.scopes import check_cases
from workbench.runtime.models import AgentRun


class GuideArgs(StrictModel):
    capability_id: str | None = Field(default=None, min_length=1, max_length=50)


FEATURES = (
    {
        "id": "workspace",
        "name": "工作区",
        "description": "保存任务要求、成员、依赖安排、指定输入和正式成果，并按阶段运行。",
        "boundary": "只有运行中阶段允许后续执行；计划文本与模型正文不改变任务阶段。",
    },
    {
        "id": "private",
        "name": "私聊",
        "description": "与指定智能体开展独立会话，也可关联用户明确授权的目标任务诊断。",
        "boundary": "私聊不自动共享其他会话历史；跨任务读取需要本次有效的诊断或输入授权。",
    },
    {
        "id": "agents",
        "name": "智能体",
        "description": "用户可创建任意角色，设置指令、SOP、Skills、运行时和启用功能，并发布版本。",
        "boundary": "角色名称不授予功能权限；已提交执行保留冻结版本。",
    },
    {
        "id": "skills",
        "name": "Skills",
        "description": "导入和查看完整方法包，由用户选择绑定；新版本保留独立的包与来源。",
        "boundary": "Skill内容和allowed-tools元数据不授予工具权限，不自动绑定角色。",
    },
    {
        "id": "runtime",
        "name": "运行时",
        "description": "配置模型连接、功能目录和隔离执行服务；运行时可按角色、任务或步骤选择。",
        "boundary": "目录存在不代表当前可调用；模型支持、资源、开关和权限须分别满足。",
    },
    {
        "id": "permissions",
        "name": "智能体管理权限",
        "description": "设置查看、创建和维护其他智能体的管理动作及目标、会话和有效期。",
        "boundary": "自身功能仅在智能体编辑页启用；管理权限不授予搜索、规划或代码执行等普通功能。",
    },
    {
        "id": "planning",
        "name": "任务规划",
        "description": "planning-with-files通过任务规划功能保存计划、发现和进度说明。",
        "boundary": "记录按运行与步骤隔离，不能替代真实运行状态、成果或验收证据。",
    },
    {
        "id": "diagnostics",
        "name": "任务状态与诊断",
        "description": "查询当前步骤真实记录；通过本次诊断case可读取目标任务获授权的状态与证据。",
        "boundary": "跨任务资料受有效期、范围和额度控制；并行分支不会自动读取同伴内容。",
    },
    {
        "id": "navigation",
        "name": "页面定位",
        "description": "页面、任务与配置入口由结构化导航目标定位，定位本身只用于打开界面。",
        "boundary": "目标须经前后端校验；导航不授予读取权限，也不执行变更或启动任务。",
    },
)


def _authorized(session, actor, identity):
    try:
        from workbench.capabilities.authorization import authorize_capability

        authorize_capability(session, actor, identity)
    except DomainError as exc:
        return False, exc.message
    return True, None


def _runtime_support(snapshot, requires):
    driver = snapshot.get("runtime_driver") or {}
    control = driver.get("controls", {}).get("platform_tools")
    if control is False:
        return False, "当前运行时驱动不支持平台工具"
    if driver.get("kind") == "agent_executor" and control is not True:
        return None, "当前执行器未确认支持平台工具，支持情况未知"
    profile = (snapshot.get("effective_runtime") or {}).get("profile") or {}
    unsupported = [feature for feature in requires if profile.get(feature) is False]
    if unsupported:
        return False, "运行时档案声明不支持：" + "、".join(unsupported)
    unknown = [feature for feature in requires if profile.get(feature) is not True]
    if unknown:
        return None, "运行时档案未确认支持：" + "、".join(unknown) + "；尚未实际验证"
    return True, None


def _resource_ready(session, run, step, actor, provider):
    inputs = run.manifest.get("inputs", {})
    reason = provider.availability(inputs, actor.agent_id) if provider.availability else None
    if reason:
        return False, reason
    if provider.resource_kind == "diagnosis":
        cases = check_cases(session, run, actor.agent_id)
        for case in cases:
            bound_case(session, run, step, case.id)
        if not cases:
            return False, "本次执行未关联有效的目标任务诊断授权"
        if provider.id == "tasks.inspect" and not any(c.used_reads < c.max_reads for c in cases):
            return False, "本次诊断读取额度已用尽"
    elif provider.resource_kind in ("research", "environment"):
        key = (
            "research_connection"
            if provider.resource_kind == "research"
            else "environment_connection"
        )
        frozen = inputs.get(key)
        if not frozen:
            return False, "本次执行缺少所需服务连接"
        current = freeze(session, frozen["id"], provider.resource_kind)
        if any(
            current.get(key) != frozen.get(key)
            for key in ("revision", "provider", "provider_version")
        ):
            return False, "服务连接已变化，请创建新执行"
    elif provider.resource_kind and not provider.availability:
        return None, "此功能未提供资源就绪检查，当前资源状态未知"
    return True, None


def _current(session, run, step, actor, actor_snapshot, entry, chosen, execution_active):
    reasons = []
    provider = None
    try:
        provider = (
            capabilities.get(chosen["id"], chosen["version"])
            if chosen
            else configured_provider(session, entry["id"])
        )
    except DomainError as exc:
        reasons.append(exc.message)
    installed = provider is not None
    globally_enabled = enabled(session, entry["id"])
    if not globally_enabled:
        reasons.append("此功能已全局停用")
    selected = chosen is not None
    if not selected:
        reasons.append("当前步骤未选择此功能")
    authorized, reason = _authorized(session, actor, entry["id"])
    if reason:
        reasons.append(reason)
    frozen_valid = True
    if chosen and installed:
        try:
            provider = live_check(session, actor, chosen)
        except DomainError as exc:
            frozen_valid = False
            reasons.append(exc.message)
    resource_ready, runtime_support = None, None
    if provider:
        try:
            resource_ready, reason = _resource_ready(session, run, step, actor, provider)
        except DomainError as exc:
            resource_ready, reason = False, exc.message
        if reason:
            reasons.append(reason)
        runtime_support, reason = _runtime_support(actor_snapshot, provider.requires)
        if reason:
            reasons.append(reason)
    if not execution_active:
        reasons.append("当前任务不处于可执行阶段")
    conditions = (
        installed,
        globally_enabled,
        selected,
        authorized,
        resource_ready,
        runtime_support,
        frozen_valid,
        execution_active,
    )
    callable_now = False if False in conditions else None if None in conditions else True
    return {
        "installed": installed,
        "enabled": globally_enabled,
        "selected": selected,
        "authorized": authorized,
        "resource_ready": resource_ready,
        "runtime_support": runtime_support,
        "callable": callable_now,
        "reason": "；".join(dict.fromkeys(reasons))
        if reasons
        else "本地前置检查通过；服务未探测，调用时仍需重新校验",
    }


def describe(session, run, step, args=None):
    """Read only the catalog and the invoking step's frozen/local configuration."""
    args = args or GuideArgs()
    actor = actor_for(session, run, step)
    record = session.scalar(
        select(AgentRun).where(
            AgentRun.issue_run_id == run.id,
            AgentRun.slot == step.slot,
        )
    )
    snapshot = selected_snapshot(run, step, record)
    selected = {c["id"]: c for c in snapshot.get("capabilities", [])}
    entries = list_capabilities(session)
    if args.capability_id:
        entries = [entry for entry in entries if entry["id"] == args.capability_id]
        if not entries:
            raise NotFound("平台功能")
    item = session.get(Conversation, run.conversation_id) if run.conversation_id else None
    active = run.status == "running" and (
        not item or item.kind != "workspace" or item.stage == "running"
    )
    result = []
    for entry in entries:
        chosen = selected.get(entry["id"])
        definition = chosen or entry
        result.append(
            {
                **{
                    key: definition[key]
                    for key in ("id", "name", "version", "description", "category", "effect")
                },
                "current": _current(session, run, step, actor, snapshot, entry, chosen, active),
            }
        )
    return {
        "observed_at": now(),
        "timezone": "UTC",
        "validation": "local_configuration_only",
        "coverage": "仅查询能力目录和当前步骤的冻结配置与实时授权；未读取其他任务内容、解密凭据或探测网络服务。运行时档案未知时不宣称支持。",
        "features": [dict(feature) for feature in FEATURES],
        "capabilities": result,
    }
