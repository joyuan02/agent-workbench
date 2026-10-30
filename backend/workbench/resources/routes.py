from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import artifacts, database, session, settings
from workbench.common import StrictModel, now
from workbench.errors import Conflict, DomainError, NotFound
from workbench.permissions.policy import write_audit
from workbench.resources import connections, diagnostics
from workbench.resources.models import DiagnosticCase, RepairPlan, WebSource
from workbench.resources.registry import services
from workbench.resources.schemas import (
    AgentSetup,
    CaseCreate,
    ConnectionCreate,
    ConnectionUpdate,
    RepairDecision,
)

router = APIRouter(tags=["services-and-diagnostics"])
Db = Annotated[Session, Depends(session)]


class Revision(StrictModel):
    expected_revision: int


@router.get("/service-connections/{identity}/agent-configuration")
async def agent_configuration(identity: str, request: Request):
    from workbench.resources.gateway import gateway_request

    with database(request).transaction() as db:
        row = connections.get(db, identity, "environment")
        snapshot = connections.freeze(db, row.id, "environment")
        config, key = connections.resolve(db, snapshot, settings(request), "environment")
    return await gateway_request(config, key, "GET", "/agent-configuration")


@router.post("/service-connections/{identity}/agent-configuration")
async def configure_agent(identity: str, data: AgentSetup, request: Request):
    from workbench.resources.gateway import gateway_request

    with database(request).transaction() as db:
        row = connections.get(db, identity, "environment")
        snapshot = connections.freeze(db, row.id, "environment")
        config, key = connections.resolve(db, snapshot, settings(request), "environment")
    body = {"model": data.model, "expected_revision": data.expected_revision}
    if data.api_key is not None:
        body["api_key"] = data.api_key.get_secret_value()
    result = await gateway_request(config, key, "POST", "/agent-configuration", body=body)
    with database(request).transaction() as db:
        write_audit(
            db,
            "connections.agent_configure",
            "更新独立编码配置",
            {
                "connection_id": identity,
                "configured": result.get("configured"),
                "credential_storage": "execution_service",
            },
        )
    return result


class Cleanup(StrictModel):
    inventory_hash: str


@router.get("/storage/cleanup-preview")
def cleanup_preview(request: Request, db: Db):
    from workbench.resources.maintenance import preview

    return preview(db, artifacts(request))


@router.post("/storage/cleanup")
def cleanup(data: Cleanup, request: Request, db: Db):
    from workbench.resources.maintenance import collect

    return collect(db, artifacts(request), data.inventory_hash)


@router.get("/service-providers")
def providers():
    return [
        {
            "id": p.id,
            "version": p.version,
            "kind": p.kind,
            "name": p.name,
            "config_schema": p.options.model_json_schema(),
        }
        for p in services.values()
    ]


@router.get("/service-connections")
def list_connections(db: Db):
    return connections.list_connections(db)


@router.post("/service-connections", status_code=201)
def create_connection(data: ConnectionCreate, request: Request, db: Db):
    return connections.save(db, data, settings(request))


@router.patch("/service-connections/{identity}")
def update_connection(identity: str, data: ConnectionUpdate, request: Request, db: Db):
    return connections.save(db, data, settings(request), identity)


@router.post("/service-connections/{identity}/test")
async def test_connection(identity: str, request: Request):
    with database(request).transaction() as db:
        row = connections.get(db, identity)
        provider = services.get(row.provider, row.provider_version)
        snapshot = connections.freeze(db, row.id, provider.kind)
        config, key = connections.resolve(db, snapshot, settings(request), provider.kind)
    failure = None
    try:
        if snapshot["provider"] == "tavily":
            if not key:
                raise DomainError("web_credential", "联网服务缺少 Tavily API Key")
            from workbench.resources.research import tavily_request

            result = await tavily_request(
                database(request),
                config,
                key,
                "search",
                {"query": "Tavily documentation", "max_results": 1, "include_usage": True},
            )
            receipt = {
                "state": "connected",
                "tested": ["search"],
                "untested": ["extract", "domain_and_date_coverage"],
                "usage": result.get("usage"),
            }
        else:
            from workbench.resources.gateway import gateway_request

            receipt = await gateway_request(config, key, "GET", "/health")
            receipt["state"] = (
                "connected"
                if receipt.get("isolation_ready") is True
                and receipt.get("protocol") == "workbench-sandbox/1"
                else "unavailable"
            )
    except DomainError as exc:
        failure = exc
        receipt = {"state": "failed", "code": exc.code, "message": exc.message}
    receipt.update(checked_at=now(), revision=snapshot["revision"])
    with database(request).transaction() as db:
        row = connections.get(db, identity)
        if row.revision != snapshot["revision"]:
            raise Conflict("连接在检查期间发生变化，请使用当前配置重新检查")
        row.last_test = {
            k: v
            for k, v in receipt.items()
            if k
            in ("state", "code", "checked_at", "revision", "tested", "untested", "isolation_ready")
        }
        write_audit(
            db,
            "connections.test",
            "执行服务连接测试",
            {"connection_id": identity, "result": receipt},
        )
    if failure:
        raise failure
    return receipt


@router.get("/diagnostic-cases")
def list_cases(source_conversation_id: str, db: Db):
    rows = db.scalars(
        select(DiagnosticCase)
        .where(DiagnosticCase.source_conversation_id == source_conversation_id)
        .order_by(DiagnosticCase.created_at.desc())
    )
    return [diagnostics.describe_case(db, c) for c in rows]


@router.post("/diagnostic-cases", status_code=201)
def create_case(data: CaseCreate, db: Db):
    return diagnostics.create_case(db, data)


@router.post("/diagnostic-cases/{identity}/revoke")
def revoke_case(identity: str, data: Revision, db: Db):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    case = db.get(DiagnosticCase, identity)
    if not case:
        raise NotFound("诊断授权")
    if case.revision != data.expected_revision:
        raise Conflict("诊断范围已变化")
    case.revoked_at, case.revision = now(), case.revision + 1
    write_audit(db, "diagnostics.revoke", "撤销诊断授权", {"case_id": identity})
    return diagnostics.describe_case(db, case)


@router.get("/repair-plans")
def list_repairs(source_conversation_id: str, db: Db):
    rows = db.scalars(
        select(RepairPlan)
        .join(DiagnosticCase, DiagnosticCase.id == RepairPlan.case_id)
        .where(DiagnosticCase.source_conversation_id == source_conversation_id)
        .order_by(RepairPlan.created_at.desc())
    )
    return [diagnostics.describe_repair(p, db) for p in rows]


@router.post("/repair-plans/{identity}/decision")
def decide_repair(identity: str, data: RepairDecision, request: Request, db: Db):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    plan = db.get(RepairPlan, identity)
    if not plan:
        raise NotFound("修复提案")
    if plan.revision != data.expected_revision or plan.status != "proposed":
        raise Conflict("修复提案已变化")
    if data.decision == "reject":
        plan.status, plan.revision = "rejected", plan.revision + 1
        write_audit(db, "repairs.reject", "拒绝修复提案", diagnostics.describe_repair(plan))
        return diagnostics.describe_repair(plan)
    return diagnostics.apply_repair(db, plan, settings(request), artifacts(request))


@router.get("/issue-runs/{run_id}/web-sources")
def sources(run_id: str, db: Db):
    rows = db.scalars(
        select(WebSource).where(WebSource.issue_run_id == run_id).order_by(WebSource.created_at)
    )
    return [
        {
            "source_id": "web:" + s.id,
            "step_id": s.step_id,
            "kind": s.kind,
            "url": s.url,
            "title": s.title,
            "hash": s.content_hash,
            "created_at": s.created_at,
            **s.metadata_json,
        }
        for s in rows
    ]


@router.get("/web-sources/{identity}")
def source_content(identity: str, request: Request, db: Db):
    row = db.get(WebSource, identity.removeprefix("web:"))
    if not row:
        raise NotFound("网页来源")
    return {
        "source_id": "web:" + row.id,
        "url": row.url,
        "title": row.title,
        "kind": row.kind,
        "hash": row.content_hash,
        "created_at": row.created_at,
        "content": artifacts(request).read(row),
        **row.metadata_json,
    }
