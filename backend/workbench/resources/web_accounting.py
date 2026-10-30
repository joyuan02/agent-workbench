"""Durable reservations and dispatch observations, independent from tool queues."""

import math
from contextvars import ContextVar

from sqlalchemy import select

from workbench.capabilities.models import CapabilityOperation
from workbench.common import now
from workbench.errors import DomainError
from workbench.resources.models import WebRequestAttempt, WebSource
from workbench.resources.schemas import ResearchPolicy
from workbench.runtime.models import IssueRun

ACTIVE_ATTEMPT = ContextVar("web_request_attempt", default=None)
WEB_PROTECTIONS = frozenset(
    {
        "web_search_protection",
        "web_read_protection",
        "web_rate_limited",
        "web_account_limit",
        "web_authentication",
        "web_request_unknown",
        "web_verification_incomplete",
    }
)


def modern_research(run):
    return run.manifest.get("inputs", {}).get("research_policy_version") == 2


def policy_for(run):
    raw = dict(run.manifest.get("inputs", {}).get("research", {}))
    if not modern_research(run):
        raw["budget_mode"] = "custom"
    return ResearchPolicy.model_validate(raw)


def reserve(database, context, kind):
    with database.transaction() as session:
        # A write to the owning run serializes admission across workers and processes.
        from sqlalchemy import update

        session.execute(
            update(IssueRun).where(IssueRun.id == context["run_id"]).values(id=IssueRun.id)
        )
        run = session.get(IssueRun, context["run_id"])
        operation = session.get(CapabilityOperation, context["operation_id"])
        if (
            not operation
            or operation.issue_run_id != run.id
            or operation.step_id != context["step_id"]
            or operation.capability_id != "web." + kind
        ):
            raise DomainError("web_operation_scope", "联网请求不属于当前执行", 403)
        if run.status != "running":
            raise DomainError("execution_interrupted", "执行已停止")
        previous = session.scalar(
            select(WebRequestAttempt)
            .where(WebRequestAttempt.operation_id == operation.id)
            .order_by(WebRequestAttempt.number.desc())
            .limit(1)
        )
        if previous and previous.state in ("reserved", "sending", "unknown", "succeeded"):
            # A persisted reservation after process loss cannot prove no send occurred.
            raise DomainError(
                "web_request_unknown",
                "上次联网请求或结果提交尚未确认，未自动重复请求；请核对记录后重新联网核验",
            )
        if previous and previous.retry_at and previous.retry_at > now():
            raise DomainError(
                "web_rate_limited",
                "联网服务仍在等待期，请稍后继续",
                details={"retry_at": previous.retry_at},
            )
        policy = policy_for(run)
        if policy.budget_mode == "custom":
            attempts = list(
                session.scalars(
                    select(WebRequestAttempt).where(
                        WebRequestAttempt.issue_run_id == run.id,
                        WebRequestAttempt.kind == kind,
                        WebRequestAttempt.state != "not_sent",
                    )
                )
            )
            total = len(attempts)
            step_total = sum(a.step_id == context["step_id"] for a in attempts)
            if not modern_research(run):
                # Old receipts are not fabricated into sent requests.
                historical = list(
                    session.scalars(
                        select(CapabilityOperation).where(
                            CapabilityOperation.issue_run_id == run.id,
                            CapabilityOperation.capability_id == "web." + kind,
                            CapabilityOperation.status.in_(("applied", "failed", "unknown")),
                            ~CapabilityOperation.id.in_(select(WebRequestAttempt.operation_id)),
                        )
                    )
                )
                total += len(historical)
                step_total += sum(a.step_id == context["step_id"] for a in historical)
            extensions = run.manifest.get("execution_limits", {}).get("web_extensions", {})
            extra = extensions.get(kind, {})
            cap = policy.max_searches if kind == "search" else policy.max_reads
            step_cap = (
                policy.max_searches_per_step if kind == "search" else policy.max_reads_per_step
            )
            if total >= cap + extra.get("total", 0) or step_total >= step_cap + extra.get(
                "steps", {}
            ).get(context["step_id"], 0):
                code = "web_" + kind + "_protection" if modern_research(run) else "web_step_budget"
                raise DomainError(code, "已达到自定义联网保护，已保存结果；可继续执行剩余请求", 403)
        attempt = WebRequestAttempt(
            operation_id=operation.id,
            issue_run_id=run.id,
            step_id=context["step_id"],
            kind=kind,
            number=previous.number + 1 if previous else 1,
            state="reserved",
        )
        session.add(attempt)
        session.flush()
        return attempt.id


def dispatched(database):
    identity = ACTIVE_ATTEMPT.get()
    if identity:
        with database.transaction() as session:
            row = session.get(WebRequestAttempt, identity)
            if row:
                row.state, row.dispatched_at = "sending", now()


def settle(database, identity, *, data=None, error=None):
    with database.transaction() as session:
        row = session.get(WebRequestAttempt, identity)
        if not row:
            return
        row.finished_at = now()
        if error is None:
            row.state = "succeeded"
            row.dispatched_at = row.dispatched_at or now()
            usage = data.get("usage") if isinstance(data, dict) else None
            # Persist numerical provider usage only; never arbitrary response or credentials.
            row.reported_usage = (
                {
                    k: v
                    for k, v in usage.items()
                    if k in ("credits",) and type(v) in (int, float) and v >= 0 and math.isfinite(v)
                }
                if isinstance(usage, dict)
                else None
            )
        else:
            details = error.details if isinstance(error, DomainError) else {}
            row.code = error.code if isinstance(error, DomainError) else "web_request_unknown"
            row.http_status = details.get("diagnostics", {}).get("http_status")
            row.retry_at = details.get("retry_at")
            if details.get("request_sent") is True or row.http_status is not None:
                row.dispatched_at = row.dispatched_at or now()
            if details.get("outcome_known"):
                row.state = "failed"
            elif row.dispatched_at or details.get("request_sent"):
                row.state = "unknown"
            else:
                row.state = "not_sent"


def summary(session, run):
    if not run or run.manifest.get("inputs", {}).get("research", {}).get("mode", "off") == "off":
        return None
    rows = list(
        session.scalars(select(WebRequestAttempt).where(WebRequestAttempt.issue_run_id == run.id))
    )
    operations = list(
        session.scalars(
            select(CapabilityOperation).where(
                CapabilityOperation.issue_run_id == run.id,
                CapabilityOperation.capability_id.in_(("web.search", "web.read")),
            )
        )
    )

    def dispatched_kind(kind):
        return sum(
            r.kind == kind and (r.dispatched_at is not None or r.state == "unknown") for r in rows
        )

    pending = sum(o.status in ("queued", "running") for o in operations)
    states = {o.id: o.status for o in operations}
    unknown_ids = {
        r.operation_id
        for r in rows
        if r.state == "unknown"
        or (r.state in ("sending", "reserved") and states.get(r.operation_id) != "running")
    } | {o.id for o in operations if o.result.get("code") == "web_request_unknown"}
    unknown = len(unknown_ids)
    success = sum(r.state == "succeeded" for r in rows)
    failed = sum(r.state == "failed" for r in rows)
    cached = sum(o.result.get("cached") is True for o in operations)
    incomplete = bool(operations) and (
        pending or unknown or not any(o.status == "applied" for o in operations)
    )
    usage_rows = [r.reported_usage for r in rows if r.dispatched_at is not None]
    known = [
        u["credits"]
        for u in usage_rows
        if isinstance(u, dict) and type(u.get("credits")) in (int, float)
    ]
    legacy_unknown = bool(operations and not rows and not modern_research(run))
    blocked = None
    if unknown:
        blocked = "联网请求结果未知，不能自动重发；请核对记录，取消原执行后可按新策略重新联网核验。"
    policy = policy_for(run)
    if run.finish_reason == "web_search_protection" and (
        policy.max_searches == 0 or policy.max_searches_per_step == 0
    ):
        blocked = "自定义搜索上限为0，请修改设置后创建新执行。"
    if run.finish_reason == "web_read_protection" and (
        policy.max_reads == 0 or policy.max_reads_per_step == 0
    ):
        blocked = "自定义网页读取上限为0，请修改设置后创建新执行。"
    retry_after = max(0, int(max((r.retry_at or 0 for r in rows), default=0) - now() + 0.999))
    return {
        "policy_version": 2 if modern_research(run) else 1,
        "budget_mode": policy_for(run).budget_mode,
        "search_attempts": None if legacy_unknown else dispatched_kind("search"),
        "read_attempts": None if legacy_unknown else dispatched_kind("read"),
        "successful_requests": None if legacy_unknown else success,
        "failed_requests": None if legacy_unknown else failed,
        "unknown_requests": None if legacy_unknown else unknown,
        "cached_reads": None if legacy_unknown else cached,
        "continuation_blocked": blocked,
        "retry_after_seconds": retry_after if run.finish_reason == "web_rate_limited" else 0,
        "pending_operations": pending,
        "status": "incomplete"
        if incomplete
        else "historical_unknown"
        if legacy_unknown
        else "results_available"
        if success or cached
        else "not_requested",
        "reported_credits": sum(known) if known and len(known) == len(usage_rows) else None,
        "cost": None,
        "historical_dispatch_unknown": legacy_unknown,
    }


def require_research_result(session, run, step, content):
    if not modern_research(run):
        return
    operations = list(
        session.scalars(
            select(CapabilityOperation).where(
                CapabilityOperation.step_id == step.id,
                CapabilityOperation.capability_id.in_(("web.search", "web.read")),
            )
        )
    )
    # Only a requested research operation makes this mandatory. Enabling search
    # alone does not require networking for arithmetic or unrelated local work.
    applied_ids = {o.id for o in operations if o.status == "applied"}
    stored_sources = list(
        session.scalars(
            select(WebSource).where(
                WebSource.step_id == step.id, WebSource.operation_id.in_(applied_ids)
            )
        )
    )
    successful = any(
        o.status == "applied"
        and (
            isinstance(o.result.get("results"), list)
            if o.capability_id == "web.search"
            else o.result.get("read_status") == "extracted"
        )
        for o in operations
    )
    successful = successful or bool(stored_sources)
    read_requested = any(o.capability_id == "web.read" for o in operations)
    read_received = any(
        o.capability_id == "web.read"
        and o.status == "applied"
        and o.result.get("read_status") == "extracted"
        for o in operations
    )
    read_received = read_received or any(
        s.kind == "page" and s.metadata_json.get("read_status") == "extracted"
        for s in stored_sources
    )
    if (operations or run.manifest.get("inputs", {}).get("research_recheck_only")) and (
        not successful or (read_requested and not read_received)
    ):
        raise DomainError(
            "web_verification_incomplete",
            "联网核验未完成，当前只有草稿；请检查联网记录后继续或重新核验",
            details={"partial_response": content},
        )


def continue_web(session, run, limits, reason):
    rows = list(
        session.scalars(select(WebRequestAttempt).where(WebRequestAttempt.issue_run_id == run.id))
    )
    if reason == "web_request_unknown" or any(
        r.state in ("reserved", "sending", "unknown") for r in rows
    ):
        raise DomainError(
            "web_request_unknown",
            "有请求的发送或提交结果未知，未自动重发；请保留记录，取消后按新策略重新联网核验",
        )
    future = max((r.retry_at or 0 for r in rows), default=0)
    if reason == "web_rate_limited" and future > now():
        raise DomainError("web_rate_limited", "服务仍处于限流等待期，请稍后继续")
    if reason not in ("web_search_protection", "web_read_protection"):
        return
    kind = "search" if reason == "web_search_protection" else "read"
    policy = policy_for(run)
    cap = policy.max_searches if kind == "search" else policy.max_reads
    step_cap = policy.max_searches_per_step if kind == "search" else policy.max_reads_per_step
    if cap == 0 or step_cap == 0:
        raise DomainError("web_zero_limit", "自定义联网上限为0，请修改设置后创建新执行")
    extra = limits.setdefault("web_extensions", {}).setdefault(kind, {"total": 0, "steps": {}})
    matching = [r for r in rows if r.kind == kind and r.state != "not_sent"]
    if len(matching) >= cap + extra["total"]:
        extra["total"] += cap
    for step_id in {r.step_id for r in matching}:
        if sum(r.step_id == step_id for r in matching) >= step_cap + extra["steps"].get(step_id, 0):
            extra["steps"][step_id] = extra["steps"].get(step_id, 0) + step_cap
