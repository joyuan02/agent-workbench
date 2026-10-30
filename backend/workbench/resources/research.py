"""Public web discovery and immutable text snapshots; no direct host URL fetching."""

import ipaddress
import json
import math
import re
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select

from workbench.common import fingerprint, now
from workbench.errors import DomainError
from workbench.resources.connections import resolve
from workbench.resources.models import WebSource
from workbench.resources.scopes import check_cases
from workbench.runtime.http_clients import client_for


def public_url(value):
    try:
        url = urlsplit(value)
        host = (url.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        if (
            url.scheme not in ("https", "http")
            or url.username
            or url.password
            or not host
            or url.port not in (None, 80, 443)
        ):
            raise ValueError()
        try:
            if not ipaddress.ip_address(host).is_global:
                raise ValueError()
        except ValueError:
            # A non-IP host must be a canonical public DNS name, not an encoded address.
            if (
                ":" in host
                or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)
                or host.replace(".", "").isdigit()
                or host.endswith((".local", ".localhost", ".internal", ".test"))
            ):
                raise ValueError() from None
            for label in host.split("."):
                if label.startswith("0x") or label.startswith("-") or label.endswith("-"):
                    raise ValueError() from None
        return urlunsplit(
            (url.scheme, "[" + host + "]" if ":" in host else host, url.path or "/", url.query, "")
        )
    except (ValueError, UnicodeError, AttributeError):
        raise DomainError("web_url", "只允许无凭据的公开 HTTP/HTTPS 文本地址", 422) from None


def domain_match(host, domain):
    domain = domain.lower().strip().rstrip(".")
    return host == domain or host.endswith("." + domain)


def allowed_url(value, policy):
    url = public_url(value)
    host = urlsplit(url).hostname
    if policy.allowed_domains and not any(domain_match(host, d) for d in policy.allowed_domains):
        raise DomainError("web_domain", "网址不在允许的域名范围", 403)
    if any(domain_match(host, d) for d in policy.excluded_domains):
        raise DomainError("web_domain", "网址命中禁止域名", 403)
    if policy.mode == "urls" and url not in {public_url(u) for u in policy.allowed_urls}:
        raise DomainError("web_url_scope", "本次任务只允许指定网址", 403)
    return url


def prepare(session, run, step, settings, capability_id):
    inputs = run.manifest.get("inputs", {})
    from workbench.resources.web_accounting import policy_for

    policy = policy_for(run)
    if policy.mode == "off" or policy.historical:
        raise DomainError("web_disabled", "本次任务未开放实时联网", 403)
    if capability_id == "web.search" and policy.mode != "search":
        raise DomainError("web_search_scope", "本次只允许读取指定网址", 403)
    cases = check_cases(session, run)
    if cases and (not policy.allow_task_egress or any(not c.allow_egress for c in cases)):
        raise DomainError("web_egress", "诊断读取权不包含对外发送权；本次联网被阻止", 403)
    snapshot = inputs.get("research_connection")
    if not snapshot:
        raise DomainError("web_connection", "联网服务尚未配置")
    config, key = resolve(session, snapshot, settings, "research")
    if not key:
        raise DomainError("web_credential", "联网服务缺少 API Key")
    return policy, config, key


async def tavily_request(database, config, key, endpoint, body):
    from workbench.channels.gate import admit
    from workbench.channels.retry import retry_delay

    gate = SimpleNamespace(
        base_url="https://api.tavily.com",
        account_group="",
        max_concurrent_calls=2,
        requests_per_minute=30,
        total_timeout_seconds=config["timeout_seconds"],
    )
    async with admit(database, gate, key):
        try:
            async with client_for(
                "tavily:" + fingerprint(key),
                timeout=config["timeout_seconds"],
                follow_redirects=False,
                trust_env=True,
            ) as client:
                from workbench.resources.web_accounting import dispatched

                dispatched(database)
                async with client.stream(
                    "POST",
                    "https://api.tavily.com/" + endpoint,
                    headers={"Authorization": "Bearer " + key},
                    json=body,
                ) as response:
                    if not 200 <= response.status_code < 300:
                        status = response.status_code
                        code, message = (
                            ("web_rate_limited", "Tavily 暂时限流，请等待后继续")
                            if status == 429
                            else (
                                "web_account_limit",
                                "Tavily 账号的套餐或按量使用限额已达到，请检查服务账号",
                            )
                            if status in (432, 433)
                            else (
                                "web_authentication",
                                "Tavily API Key 未通过鉴权，请检查连接；修改连接后请重新联网核验",
                            )
                            if status == 401
                            else (
                                "web_provider",
                                f"联网服务返回 HTTP {status}，请查看记录；不能据此认定账号额度不足",
                            )
                        )
                        wait = retry_delay(response.headers) if status in (429, 503) else 0
                        wait = min(86400, max(0, wait)) if math.isfinite(wait) else 0
                        raise DomainError(
                            code,
                            message,
                            429 if status == 429 else 502,
                            details={
                                "request_sent": True,
                                "outcome_known": True,
                                "retry_at": now() + max(2, wait) if status == 429 else None,
                                "diagnostics": {
                                    "http_status": response.status_code,
                                    "retry_after_seconds": wait,
                                },
                            },
                        )
                    chunks = bytearray()
                    async for chunk in response.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > 8 * 1024 * 1024:
                            raise DomainError("web_response_limit", "联网响应超过 8 MiB 上限")
                    data = json.loads(chunks)
                    if not isinstance(data, dict):
                        raise ValueError()
                    return data
        except httpx.TimeoutException:
            raise DomainError(
                "web_timeout", "联网请求超时；是否计费未知", details={"request_sent": True}
            ) from None
        except httpx.HTTPError:
            raise DomainError("web_connection", "联网服务连接失败；远端结果需核对") from None
        except (ValueError, TypeError):
            raise DomainError("web_protocol", "联网服务响应格式无效") from None


def save_source(session, artifacts, context, kind, url, title, text, metadata):
    digest, key = artifacts.write(text or "[未返回正文]")
    source = WebSource(
        operation_id=context["operation_id"],
        issue_run_id=context["run_id"],
        step_id=context["step_id"],
        kind=kind,
        url=url,
        title=title[:1000],
        content_hash=digest,
        storage_key=key,
        metadata_json=metadata,
    )
    session.add(source)
    session.flush()
    return {
        "source_id": "web:" + source.id,
        "kind": kind,
        "url": url,
        "title": source.title,
        "hash": digest,
        "fetched_at": source.created_at,
        **metadata,
    }


async def request_observed(database, config, key, endpoint, body, context, kind):
    from workbench.resources.web_accounting import ACTIVE_ATTEMPT, reserve, settle

    identity = reserve(database, context, kind)
    token = ACTIVE_ATTEMPT.set(identity)
    try:
        data = await tavily_request(database, config, key, endpoint, body)
        settle(database, identity, data=data)
        return data
    except BaseException as exc:
        settle(database, identity, error=exc)
        raise
    finally:
        ACTIVE_ATTEMPT.reset(token)


async def search(database, artifacts, settings, context, args):
    from workbench.runtime.models import IssueRun, RunStep

    with database.transaction() as session:
        run, step = (
            session.get(IssueRun, context["run_id"]),
            session.get(RunStep, context["step_id"]),
        )
        policy, config, key = prepare(session, run, step, settings, "web.search")
    body = {
        "query": args.query,
        "max_results": args.max_results,
        "search_depth": "basic",
        "include_answer": False,
        "include_raw_content": False,
        "include_usage": True,
        "include_domains": policy.allowed_domains,
        "exclude_domains": policy.excluded_domains,
    }
    if args.date_from:
        body["start_date"] = args.date_from
    if args.date_to:
        body["end_date"] = args.date_to
    data = await request_observed(database, config, key, "search", body, context, "search")
    results = []
    with database.transaction() as session:
        prepare(
            session,
            session.get(IssueRun, context["run_id"]),
            session.get(RunStep, context["step_id"]),
            settings,
            "web.search",
        )
        for row in data.get("results", [])[: args.max_results]:
            try:
                url = allowed_url(row.get("url", ""), policy)
            except DomainError:
                continue
            snippet = str(row.get("content", ""))[:16000]
            result = save_source(
                session,
                artifacts,
                context,
                "discovery",
                url,
                str(row.get("title", "")),
                snippet,
                {
                    "read_status": "search_summary",
                    "published_at": row.get("published_date"),
                    "date_basis": "provider" if row.get("published_date") else "unknown",
                    "query": args.query,
                },
            )
            results.append({**result, "snippet": snippet})
    return {
        "results": results,
        "empty": not results,
        "usage": data.get("usage"),
        "observed_at": now(),
        "message": "搜索摘要仅用于发现；关键判断请读取正文并引用 web:来源ID。",
    }


async def read(database, artifacts, settings, context, args):
    from workbench.runtime.models import IssueRun, RunStep

    if bool(args.url) == bool(args.source_id):
        raise DomainError("web_arguments", "请选择来源ID或URL之一")
    with database.transaction() as session:
        run, step = (
            session.get(IssueRun, context["run_id"]),
            session.get(RunStep, context["step_id"]),
        )
        policy, config, key = prepare(session, run, step, settings, "web.read")
        if args.source_id:
            source = session.get(WebSource, args.source_id.removeprefix("web:"))
            if not source or source.issue_run_id != run.id or source.step_id != step.id:
                raise DomainError("web_source_scope", "来源不在本步骤可见范围", 403)
            url = source.url
        else:
            url = args.url
        url = allowed_url(url, policy)
        if policy.require_verified_final_url:
            raise DomainError(
                "web_final_url_unknown", "此实现不能证明最终重定向地址，无法满足严格最终地址校验"
            )
        previous = (
            None
            if args.refresh
            else session.scalar(
                select(WebSource)
                .where(
                    WebSource.issue_run_id == run.id,
                    WebSource.step_id == step.id,
                    WebSource.kind == "page",
                    WebSource.url == url,
                )
                .order_by(WebSource.created_at.desc())
                .limit(1)
            )
        )
        if previous:
            return {
                "source_id": "web:" + previous.id,
                "url": previous.url,
                "hash": previous.content_hash,
                "read_status": previous.metadata_json["read_status"],
                "text": artifacts.read(previous)[:8000],
                "cached": True,
                "fetched_at": previous.created_at,
            }
    data = await request_observed(
        database,
        config,
        key,
        "extract",
        {"urls": [url], "format": "text", "include_usage": True},
        context,
        "read",
    )
    rows = data.get("results", [])
    if not rows:
        return {
            "read_status": "unavailable",
            "url": url,
            "message": "未获取正文，不作为已读取证据",
            "usage": data.get("usage"),
        }
    row = rows[0]
    actual_url = allowed_url(row.get("url", url), policy)
    text = row.get("raw_content")
    if not isinstance(text, str) or not text.strip():
        return {"read_status": "empty", "url": actual_url}
    if len(text.encode()) > 4 * 1024 * 1024:
        raise DomainError("web_content_limit", "正文过大，未将其作为完整证据")
    with database.transaction() as session:
        prepare(
            session,
            session.get(IssueRun, context["run_id"]),
            session.get(RunStep, context["step_id"]),
            settings,
            "web.read",
        )
        result = save_source(
            session,
            artifacts,
            context,
            "page",
            actual_url,
            str(row.get("title", actual_url)),
            text,
            {
                "read_status": "extracted",
                "final_url_verified": False,
                "published_at": None,
                "date_basis": "unknown",
                "extractor": "tavily-extract/1",
                "total_chars": len(text),
                "complete": "unknown",
            },
        )
    return {
        **result,
        "text": text[:8000],
        "next_start": 8000 if len(text) > 8000 else None,
        "citation": result["source_id"] + "@0:" + str(min(8000, len(text))),
        "usage": data.get("usage"),
        "message": "正文已提取；网页完整性及最终重定向未获独立证明。引用该来源ID，可分页回读保存正文。",
    }
