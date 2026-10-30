"""Reserve under a transaction; execute outside it; publish only under the lease."""

import asyncio
import json
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import func, select

from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.service import live_check
from workbench.common import now
from workbench.errors import Conflict, DomainError, LeaseLost
from workbench.permissions.policy import actor_for
from workbench.policies import MAX_CAPABILITY_CALLS_PER_TASK


def denied(exc):
    return SimpleNamespace(
        status="denied", result={"status": "denied", "code": exc.code, "message": exc.message}
    )


def prepare(session, run, step, attempt, call, snapshots):
    snapshot = next((s for s in snapshots if s["tool"]["name"] == call["name"]), None)
    if not snapshot:
        return denied(DomainError("capability_forbidden", "此步骤未选择该功能", 403))
    actor = actor_for(session, run, step)
    try:
        provider = live_check(session, actor, snapshot)
        if (
            run.manifest.get("inputs", {}).get("research_recheck_only")
            and provider.effect == "write"
        ):
            raise DomainError(
                "research_recheck_readonly", "联网重新核验只允许读取与计算，不重复外部写操作", 403
            )
        if run.status != "running":
            raise DomainError("run_stopped", "执行已停止", 403)
        args = provider.arguments.model_validate(call["arguments"])
        existing = session.scalar(
            select(CapabilityOperation).where(
                CapabilityOperation.attempt_id == attempt.id,
                CapabilityOperation.call_id == call["id"],
            )
        )
        if existing:
            if existing.capability_id != provider.id or existing.arguments != args.model_dump():
                raise Conflict("工具调用标识已被用于不同参数")
            return existing
        limit = MAX_CAPABILITY_CALLS_PER_TASK
        count = session.scalar(
            select(func.count())
            .select_from(CapabilityOperation)
            .where(CapabilityOperation.issue_run_id == run.id)
        )
        from workbench.resources.web_accounting import modern_research

        if count >= limit and not modern_research(run):
            raise DomainError("capability_budget", "本次任务的功能调用额度已用尽", 403)
        operation = CapabilityOperation(
            issue_run_id=run.id,
            step_id=step.id,
            attempt_id=attempt.id,
            call_id=call["id"],
            capability_id=provider.id,
            snapshot=snapshot,
            arguments=args.model_dump(),
            status="queued",
            result={},
        )
        session.add(operation)
        session.flush()
        return operation
    except ValidationError:
        return denied(DomainError("capability_arguments", "功能参数不符合声明格式"))
    except DomainError as exc:
        return denied(exc)


async def execute_pending(store, lease, identities, artifacts, *, settings=None):
    """Bound independent reads; write calls remain ordered barriers."""
    group = []

    async def finish_group():
        if not group:
            return
        tasks = [
            asyncio.create_task(
                _execute_sequential(store, lease, [identity], artifacts, settings=settings)
            )
            for identity in group
        ]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        group.clear()

    for identity in identities:
        with store.database.transaction() as session:
            operation = session.get(CapabilityOperation, identity)
            independent = operation and operation.snapshot.get("effect") in ("pure", "read")
        if not independent:
            await finish_group()
            await _execute_sequential(store, lease, [identity], artifacts, settings=settings)
        else:
            group.append(identity)
            if len(group) == 3:
                await finish_group()
    await finish_group()


async def _execute_sequential(store, lease, identities, artifacts, *, settings=None):
    from workbench.runtime.models import RunStep
    from workbench.runtime.service import emit

    for identity in identities:
        with store.database.transaction() as session:
            run = store.guard(session, lease)
            if run.status != "running":
                raise DomainError("execution_interrupted", "执行已停止")
            operation = session.get(CapabilityOperation, identity)
            if not operation or operation.issue_run_id != run.id:
                raise DomainError("capability_scope", "功能操作不属于此运行", 403)
            from workbench.resources.web_accounting import modern_research

            if modern_research(run) and not operation.result.get("_execution_admitted"):
                from sqlalchemy import update

                session.execute(
                    update(type(run)).where(type(run).id == run.id).values(id=type(run).id)
                )
                used = session.scalar(
                    select(func.count())
                    .select_from(CapabilityOperation)
                    .where(
                        CapabilityOperation.issue_run_id == run.id,
                        CapabilityOperation.result["_execution_admitted"].as_boolean().is_(True),
                    )
                )
                cap = MAX_CAPABILITY_CALLS_PER_TASK + run.manifest.get("execution_limits", {}).get(
                    "capability_extension", 0
                )
                if used >= cap:
                    raise DomainError(
                        "capability_protection",
                        "本段功能操作已达到运行保护，已有回执已保存；可继续执行剩余操作",
                    )
                operation.result = {**operation.result, "_execution_admitted": True}
            if operation.status not in ("queued", "running"):
                continue
            actor = actor_for(session, run, session.get(RunStep, operation.step_id))
            try:
                provider = live_check(session, actor, operation.snapshot)
                from workbench.resources.scopes import check_cases

                check_cases(session, run, actor.agent_id)
                reason = (
                    provider.availability(run.manifest.get("inputs", {}), actor.agent_id)
                    if provider.availability
                    else None
                )
                if reason:
                    raise DomainError("capability_unavailable", reason, 403)
            except DomainError as exc:
                operation.status, operation.result = "denied", denied(exc).result
                operation.finished_at = now()
                continue
            if operation.status == "running" and not provider.retry_safe:
                operation.status = "unknown"
                operation.result = {
                    "status": "unknown",
                    "message": "上次操作结果未知，需核对后再运行",
                }
                operation.finished_at = now()
                continue
            operation.status = "running"
            arguments = provider.arguments.model_validate(operation.arguments)
            remaining = (
                run.manifest.get("execution_limits", {}).get("total_timeout_seconds", 3600)
                - run.active_elapsed_seconds
            )
            timeout = max(0, min(provider.timeout_seconds, remaining))
            context = {"operation_id": identity, "run_id": run.id, "step_id": operation.step_id}
            from workbench.resources.invocations import InvocationServices

            context["services"] = InvocationServices(
                store.database, artifacts, settings, context, runtime_store=store, lease=lease
            )
            emit(
                session,
                run.workflow_run_id,
                run.id,
                "capability_started",
                operation_id=identity,
                capability_id=provider.id,
            )
        # No Session, model credential or unrestricted filesystem is passed to a provider.
        protection = None
        try:
            from workbench.runtime.control import controlled_await

            result = await controlled_await(
                provider.invoke(arguments, context),
                store,
                lease,
                timeout=timeout,
            )
            if provider.output is not None:
                result = provider.output.model_validate(result).model_dump()
            if not isinstance(result, dict):
                raise DomainError("capability_protocol", "功能实现应返回结构化结果")
            body = json.dumps(result, ensure_ascii=False, allow_nan=False)
            digest, key = artifacts.write(body)
            receipt = (
                {**result, "operation_status": "applied", "status": result.get("status", "applied")}
                if len(body) <= 16000
                else {
                    "status": "applied",
                    "source_id": "capability:" + identity,
                    "content_hash": digest,
                    "total_chars": len(body),
                    "preview": body[:2000],
                    "message": "完整结果已保存，可通过上下文读取工具分页读取。",
                }
            )
            status = "applied"
        except LeaseLost:
            raise
        except asyncio.CancelledError:
            # Cancellation cannot prove whether an external write already happened.
            with store.database.transaction() as session:
                store.guard(session, lease)
                operation = session.get(CapabilityOperation, identity)
                operation.status = "failed" if provider.retry_safe else "unknown"
                operation.result = {
                    **operation.result,
                    "status": operation.status,
                    "code": "cancelled",
                    "message": "操作已中断；有副作用的结果需要核对",
                }
                operation.finished_at = now()
            raise
        except Exception as exc:
            from workbench.resources.web_accounting import WEB_PROTECTIONS, modern_research

            with store.database.transaction() as session:
                guarded = store.guard(session, lease)
                protected_web = modern_research(guarded)
            if protected_web and isinstance(exc, DomainError) and exc.code in WEB_PROTECTIONS:
                protection = exc
            ambiguous = {
                "execution_interrupted",
                "task_time_budget",
                "operation_timeout",
                "gateway_connection",
            }
            known_denial = (
                isinstance(exc, DomainError) and exc.status < 500 and exc.code not in ambiguous
            )
            known_outcome = isinstance(exc, DomainError) and exc.details.get("outcome_known")
            status = (
                "queued"
                if protection
                else "denied"
                if known_denial
                else "failed"
                if provider.retry_safe or known_outcome
                else "unknown"
            )
            receipt = {
                "status": status,
                "code": exc.code if isinstance(exc, DomainError) else "capability_error",
                "message": exc.message
                if isinstance(exc, DomainError)
                else "功能执行失败或超时，请检查运行记录",
            }
            digest, key = None, None
        with store.database.transaction() as session:
            run = store.guard(session, lease)
            operation = session.get(CapabilityOperation, identity)
            actor = actor_for(session, run, session.get(RunStep, operation.step_id))
            try:
                live_check(session, actor, operation.snapshot)
                from workbench.resources.scopes import check_cases

                check_cases(session, run, actor.agent_id)
                if run.status != "running":
                    raise DomainError("execution_interrupted", "执行已停止，结果不再发布")
            except DomainError as exc:
                status = "unknown" if provider.effect == "write" else "denied"
                receipt = {"status": status, "code": exc.code, "message": exc.message}
            prior = operation.result
            from workbench.resources.web_accounting import WEB_PROTECTIONS

            if status == "applied" and prior.get("code") in WEB_PROTECTIONS:
                prior = {k: v for k, v in prior.items() if k == "_execution_admitted"}
            operation.status, operation.result = status, {**prior, **receipt}
            operation.content_hash, operation.storage_key = digest, key
            operation.finished_at = None if status == "queued" else now()
            emit(
                session,
                run.workflow_run_id,
                run.id,
                "capability_finished",
                operation_id=identity,
                capability_id=operation.capability_id,
                status=status,
            )
        if protection:
            raise protection


def add_source(request, operation):
    if operation.storage_key:
        identity = "capability:" + operation.id
        request.setdefault("context_sources", {})[identity] = {
            "id": identity,
            "kind": "capability",
            "operation_id": operation.id,
            "name": operation.snapshot["name"],
            "hash": operation.content_hash,
            "run_id": operation.issue_run_id,
            "step_id": operation.step_id,
        }
