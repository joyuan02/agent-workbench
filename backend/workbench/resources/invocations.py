"""Narrow services bound by the backend; providers never receive a DB Session or key."""

from workbench.errors import DomainError
from workbench.runtime.models import IssueRun, RunStep


class InvocationServices:
    def __init__(self, database, artifacts, settings, identity, *, runtime_store=None, lease=None):
        self._database, self._artifacts, self._settings = database, artifacts, settings
        self._identity = dict(identity)
        self._store, self._lease = runtime_store, lease

    def mutation_scope(self, session):
        from workbench.capabilities.models import CapabilityOperation
        from workbench.capabilities.service import live_check
        from workbench.permissions.policy import actor_for
        from workbench.resources.scopes import check_cases
        from workbench.runtime.control import observe, require_running

        run = self._store.guard(session, self._lease)
        require_running(observe(self._store, self._lease, session))
        step = session.get(RunStep, self._identity["step_id"])
        operation = session.get(CapabilityOperation, self._identity["operation_id"])
        actor = actor_for(session, run, step)
        live_check(session, actor, operation.snapshot)
        check_cases(session, run, actor.agent_id)
        return run, step

    async def read_context(self, args):
        from copy import deepcopy

        from workbench.capabilities.models import CapabilityOperation
        from workbench.resources.evidence import add_web_sources
        from workbench.resources.scopes import check_cases
        from workbench.runtime.context_tools import perform
        from workbench.runtime.models import StepAttempt

        with self._database.transaction() as session:
            parent = session.get(CapabilityOperation, self._identity["operation_id"])
            run = session.get(IssueRun, self._identity["run_id"])
            check_cases(session, run)
            request = deepcopy(session.get(StepAttempt, parent.attempt_id).request)
            add_web_sources(session, request, run.id, parent.step_id, request.get("input_ids", []))
            return perform(
                request, {"arguments": args.model_dump()}, session, self._artifacts
            ).result

    async def program_host(self, name, arguments, index):
        from sqlalchemy import select

        from workbench.capabilities.execution import execute_pending, prepare
        from workbench.capabilities.models import CapabilityOperation
        from workbench.capabilities.service import selected_snapshot
        from workbench.runtime.models import AgentRun, StepAttempt

        mapping = {
            "read_context": "context.read",
            "calculate": "calculate",
            "search_web": "web.search",
            "read_web": "web.read",
        }
        identity = mapping.get(name)
        if not identity or not self._store or not self._lease:
            raise DomainError("program_function", "本次没有绑定可用的宿主工具")
        with self._database.transaction() as session:
            run = self._store.guard(session, self._lease)
            step = session.get(RunStep, self._identity["step_id"])
            record = session.scalar(
                select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
            )
            selected = selected_snapshot(run, step, record).get("capabilities", [])
            snapshot = next((s for s in selected if s["id"] == identity), None)
            if not snapshot:
                raise DomainError(
                    "program_function_scope", "嵌套工具未在本步骤选择和授权：" + identity, 403
                )
            parent = session.get(CapabilityOperation, self._identity["operation_id"])
            attempt = session.get(StepAttempt, parent.attempt_id)
            operation = prepare(
                session,
                run,
                step,
                attempt,
                {
                    "id": parent.id + "_" + str(index),
                    "name": snapshot["tool"]["name"],
                    "arguments": arguments,
                },
                selected,
            )
            if not hasattr(operation, "id"):
                return operation.result
            operation.parent_operation_id = parent.id
            child_id = operation.id
        await execute_pending(
            self._store, self._lease, [child_id], self._artifacts, settings=self._settings
        )
        with self._database.transaction() as session:
            result = session.get(CapabilityOperation, child_id)
            if result.status == "unknown":
                raise DomainError("program_host_unknown", "嵌套工具结果未知，程序未继续")
            return {**result.result, "operation_id": result.id}

    async def inspect_task(self, args):
        from workbench.resources.diagnostics import inspect

        with self._database.transaction() as session:
            return inspect(
                session,
                session.get(IssueRun, self._identity["run_id"]),
                session.get(RunStep, self._identity["step_id"]),
                args,
            )

    async def planning(self, args):
        from workbench.planning.service import perform

        with self._database.transaction() as session:
            run, step = self.mutation_scope(session)
            return perform(session, run, step, self._identity["operation_id"], args)

    async def platform_guide(self, args):
        from workbench.guidance.catalog import describe

        with self._database.transaction() as session:
            run, step = self.mutation_scope(session)
            return describe(session, run, step, args)

    async def task_status(self, args):
        from workbench.guidance.status import inspect_status

        with self._database.transaction() as session:
            run, step = self.mutation_scope(session)
            return inspect_status(session, run, step, args)

    async def platform_navigate(self, args):
        from workbench.guidance.navigation import create

        with self._database.transaction() as session:
            run, step = self.mutation_scope(session)
            return create(session, run, step, args)

    async def repair_task(self, args):
        from workbench.resources.diagnostics import propose_repair

        with self._database.transaction() as session:
            run, step = self.mutation_scope(session)
            return propose_repair(
                session,
                run,
                step,
                args,
                self._settings,
                self._artifacts,
            )

    async def search_web(self, args):
        from workbench.resources.research import search

        return await search(self._database, self._artifacts, self._settings, self._identity, args)

    async def read_web(self, args):
        from workbench.resources.research import read

        return await read(self._database, self._artifacts, self._settings, self._identity, args)

    async def workspace(self, action, args):
        from workbench.resources.gateway import workspace_action

        return await workspace_action(
            self._database, self._artifacts, self._settings, self._identity, action, args
        )

    async def scenario(self, action, args):
        from workbench.simulation.sessions import act, observe

        with self._database.transaction() as session:
            run, step = self.mutation_scope(session)
            return act(session, run, step, args) if action == "act" else observe(session, run, step)


def require_services(context):
    services = context.get("services")
    if not isinstance(services, InvocationServices):
        raise DomainError("invocation_services", "当前执行环境没有绑定所需服务")
    return services


def install():
    from pydantic import Field

    from workbench.capabilities.registry import register
    from workbench.common import StrictModel
    from workbench.framework.contracts import CapabilityProvider
    from workbench.resources import availability
    from workbench.resources.programs import ProgramArgs, execute_program
    from workbench.resources.schemas import InspectArgs, ReadWebArgs, RepairArgs, SearchArgs

    class ReadContextArgs(StrictModel):
        source_id: str
        start: int = Field(default=0, ge=0)
        length: int = Field(default=16000, ge=1, le=16000)
        cursor: str | None = Field(default=None, max_length=2000)
        selector: dict | None = None

    async def context_read(args, context):
        return await require_services(context).read_context(args)

    async def inspect(args, context):
        return await require_services(context).inspect_task(args)

    async def repair(args, context):
        return await require_services(context).repair_task(args)

    async def search(args, context):
        return await require_services(context).search_web(args)

    async def read(args, context):
        return await require_services(context).read_web(args)

    for provider in (
        CapabilityProvider(
            "compute.program",
            "1",
            "受限数据程序",
            "执行有界Python风格数据程序：赋值、if、有限for、数值和集合运算；不支持导入、属性、文件或Shell。宿主函数须另行选择和授权，最多8次。",
            "计算与执行",
            ProgramArgs,
            execute_program,
            retry_safe=False,
        ),
        CapabilityProvider(
            "context.read",
            "1",
            "原文读取（程序工具）",
            "供受控程序按来源ID读取当前步骤冻结原文；不扩展到其他任务或任意路径。",
            "资料处理",
            ReadContextArgs,
            context_read,
            effect="read",
        ),
        CapabilityProvider(
            "tasks.inspect",
            "1",
            "任务诊断读取",
            "按本次私聊关联的诊断case_id读取目标任务进展、事件、脱敏日志或获准输入；仅返回记录事实。",
            "协作与诊断",
            InspectArgs,
            inspect,
            resource_kind="diagnosis",
            availability=availability.diagnosis,
            effect="read",
            retry_safe=False,
        ),
        CapabilityProvider(
            "tasks.repair",
            "1",
            "任务修复提案",
            "为获准目标生成有版本检查的暂停、恢复或指定失败节点重试提案；仅预授权动作自动执行，否则等待用户审查。",
            "协作与诊断",
            RepairArgs,
            repair,
            resource_kind="diagnosis",
            availability=availability.diagnosis,
            effect="write",
            retry_safe=False,
        ),
        CapabilityProvider(
            "web.search",
            "1",
            "联网搜索",
            "在任务允许范围搜索公开网页，返回发现与摘要；不代表已读取正文。",
            "信息获取",
            SearchArgs,
            search,
            resource_kind="research",
            availability=availability.search,
            effect="read",
            retry_safe=False,
            timeout_seconds=60,
        ),
        CapabilityProvider(
            "web.read",
            "1",
            "网页正文读取",
            "提取本步骤可见发现或授权URL的正文并保存快照。请以 web:来源ID 引用；仅摘要不能冒充正文。",
            "信息获取",
            ReadWebArgs,
            read,
            resource_kind="research",
            availability=availability.web,
            effect="read",
            retry_safe=False,
            timeout_seconds=60,
        ),
    ):
        register(provider)
