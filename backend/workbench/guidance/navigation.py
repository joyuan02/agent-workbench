"""Structured, read-only destinations; every click rechecks the originating grant."""

from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.registry import capabilities
from workbench.capabilities.service import live_check
from workbench.common import StrictModel
from workbench.conversations.models import Conversation
from workbench.errors import DomainError, NotFound
from workbench.issues.identity import assert_available
from workbench.permissions.policy import actor_for
from workbench.resources.diagnostics import bound_case
from workbench.resources.scopes import check_cases
from workbench.runtime.models import IssueRun, RunStep

Identifier = Annotated[
    str, Field(pattern=r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
]
Page = Literal[
    "workspace",
    "private",
    "agents",
    "skills",
    "channels",
    "runs",
    "general",
    "permissions",
    "capabilities",
    "services",
    "evaluation",
    "scenarios",
    "pending",
    "audit",
]
PAGES = {
    "workspace": "工作区",
    "private": "私聊",
    "agents": "智能体",
    "skills": "Skills",
    "channels": "模型 API",
    "runs": "执行记录",
    "general": "通用设置",
    "permissions": "智能体管理权限",
    "capabilities": "能力目录",
    "services": "服务连接",
    "evaluation": "离线评估",
    "scenarios": "场景实验",
    "pending": "待确认",
    "audit": "操作记录",
}


class PageDestination(StrictModel):
    kind: Literal["page"]
    page: Page


class TaskDestination(StrictModel):
    kind: Literal["task"]
    case_id: Identifier | None = None
    step_id: Identifier | None = None


class ConfigurationDestination(StrictModel):
    kind: Literal["configuration"]
    section: Literal["permissions", "capabilities"]
    capability_id: str | None = Field(
        default=None, min_length=1, max_length=50, pattern=r"^[a-z0-9._]+$"
    )

    @model_validator(mode="after")
    def complete_configuration(self):
        if (self.section == "capabilities") != (self.capability_id is not None):
            raise ValueError(
                "能力配置需要capability_id；权限配置自动定位当前智能体，不接受其他标识"
            )
        return self


class NavigateArgs(StrictModel):
    destination: Annotated[
        PageDestination | TaskDestination | ConfigurationDestination,
        Field(discriminator="kind"),
    ]


class ResolvedTask(StrictModel):
    kind: Literal["task"] = "task"
    conversation_id: Identifier
    conversation_kind: Literal["workspace", "private"]
    run_id: Identifier | None = None
    step_id: Identifier | None = None


def destination(session, run, step, args):
    target = args.destination
    if isinstance(target, PageDestination):
        return target.model_dump(), PAGES[target.page]
    if isinstance(target, ConfigurationDestination):
        if target.section == "permissions":
            actor = actor_for(session, run, step)
            return {
                "kind": "configuration",
                "section": "permissions",
                "agent_id": actor.agent_id,
            }, "当前智能体管理权限"
        provider = capabilities.get(target.capability_id)
        return target.model_dump(exclude_none=True), provider.name + "配置"
    if target.case_id:
        case = bound_case(session, run, step, target.case_id)
        if "summary" not in case.categories:
            raise DomainError("case_category", "导航需要目标任务的summary授权", 403)
        item = session.get(Conversation, case.target_conversation_id)
        target_run = session.get(IssueRun, case.target_run_id) if case.target_run_id else None
        selected_step = target.step_id or (case.step_ids[0] if case.step_ids else None)
        if selected_step and case.step_ids and selected_step not in case.step_ids:
            raise DomainError("case_steps", "导航步骤不在诊断授权范围", 403)
        title = "获授权任务"
    else:
        if target.step_id and target.step_id != step.id:
            raise DomainError("navigation_scope", "只能定位当前步骤；其他任务需关联诊断授权", 403)
        item = session.get(Conversation, run.conversation_id) if run.conversation_id else None
        target_run, selected_step, title = run, step.id, "当前任务步骤"
    if not item:
        raise NotFound("导航任务")
    assert_available(session, item)
    if target_run and target_run.conversation_id != item.id:
        raise DomainError("navigation_scope", "导航运行与任务不匹配", 403)
    if selected_step:
        located = session.get(RunStep, selected_step)
        if not located or not target_run or located.issue_run_id != target_run.id:
            raise DomainError("navigation_scope", "导航步骤不属于目标运行", 403)
    resolved = ResolvedTask(
        conversation_id=item.id,
        conversation_kind=item.kind,
        run_id=target_run.id if target_run else None,
        step_id=selected_step,
    )
    return resolved.model_dump(exclude_none=True), title


def create(session, run, step, args):
    _target, title = destination(session, run, step, args)
    return {
        "navigation_cards": [
            {
                "id": "destination",
                "title": title,
                "description": "打开对应位置；不启动任务或修改配置",
            }
        ]
    }


def resolve(session, operation_id, card_id="destination"):
    operation = session.get(CapabilityOperation, operation_id)
    if (
        not operation
        or operation.capability_id != "platform_navigate"
        or operation.status != "applied"
        or card_id != "destination"
    ):
        raise NotFound("导航卡片")
    run = session.get(IssueRun, operation.issue_run_id)
    step = session.get(RunStep, operation.step_id)
    if not run or not step or step.issue_run_id != run.id:
        raise DomainError("navigation_scope", "导航来源已不可用", 403)
    if run.conversation_id:
        source = session.get(Conversation, run.conversation_id)
        if not source:
            raise NotFound("导航来源任务")
        assert_available(session, source)
    snapshot = operation.snapshot
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("id") != "platform_navigate"
        or not isinstance(snapshot.get("version"), str)
        or not isinstance(snapshot.get("definition_hash"), str)
    ):
        raise DomainError("navigation_source", "导航来源配置已不可用", 403)
    actor = actor_for(session, run, step)
    live_check(session, actor, snapshot)
    check_cases(session, run, actor.agent_id)
    try:
        args = NavigateArgs.model_validate(operation.arguments)
    except ValidationError:
        raise DomainError("navigation_arguments", "导航参数无效，请重新生成卡片", 403) from None
    target, _title = destination(session, run, step, args)
    return {"destination": target}


def navigation_for_operation(session, operation):
    if operation.capability_id != "platform_navigate" or operation.status != "applied":
        return {"navigation_cards": [], "navigation_status": None, "navigation_reason": None}
    try:
        resolve(session, operation.id)
        run = session.get(IssueRun, operation.issue_run_id)
        step = session.get(RunStep, operation.step_id)
        cards = create(session, run, step, NavigateArgs.model_validate(operation.arguments))[
            "navigation_cards"
        ]
        return {"navigation_cards": cards, "navigation_status": "ready", "navigation_reason": None}
    except DomainError as exc:
        if exc.code == "navigation_arguments":
            reason = "invalid_arguments"
        elif exc.code in ("capability_forbidden", "capability_disabled") or exc.code.startswith(
            "case_"
        ):
            reason = "authorization_changed"
        elif exc.code == "not_found":
            reason = "target_unavailable"
        else:
            reason = "navigation_unavailable"
        return {
            "navigation_cards": [],
            "navigation_status": "unavailable",
            "navigation_reason": reason,
        }


def cards_for_operation(session, operation):
    return navigation_for_operation(session, operation)["navigation_cards"]
