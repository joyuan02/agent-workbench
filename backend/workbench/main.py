import secrets
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from workbench.assurance import actions as _assurance_actions  # noqa: F401
from workbench.assurance import comparison as _assurance_comparison  # noqa: F401
from workbench.assurance import finalization as _assurance_finalization  # noqa: F401
from workbench.assurance import learning as _assurance_learning  # noqa: F401
from workbench.assurance.routes import router as assurance_router
from workbench.attachments.routes import router as attachment_router
from workbench.attachments.store import BlobStore
from workbench.capabilities.authorization import CAPABILITY_AUTHORITY
from workbench.capabilities.routes import router as capability_router
from workbench.catalog.routes import router as catalog_router
from workbench.channels.routes import router as channel_router
from workbench.channels.service import list_channels
from workbench.common import now
from workbench.config import PROJECT_ROOT, Settings, get_settings
from workbench.conversations.registry import import_existing_issues
from workbench.conversations.routes import router as conversation_router
from workbench.db import Database
from workbench.desktop_routes import router as desktop_router
from workbench.errors import DomainError
from workbench.evaluation.routes import router as evaluation_router
from workbench.experiment_center.routes import router as experiment_center_router
from workbench.experiments.routes import router as experiment_router
from workbench.issues.routes import router as issue_router
from workbench.memory.routes import router as memory_router
from workbench.permissions.routes import router as permission_router
from workbench.project_workflows.routes import router as project_workflow_router
from workbench.project_workflows.setup import seed_builtin
from workbench.projects.routes import router as project_router
from workbench.qq_integration.routes import router as qq_router
from workbench.qq_integration.service import QQConnector
from workbench.request_limits import RequestBodyLimit
from workbench.resources.routes import router as resource_router
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.delivery_routes import router as delivery_router
from workbench.runtime.models import IssueRun, WorkerHeartbeat, WorkflowRun
from workbench.runtime.routes import router as runtime_router
from workbench.seed import seed_workspace
from workbench.simulation.routes import router as scenario_router
from workbench.skills.routes import router as skill_router

_DESKTOP_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' blob: data:; media-src 'self' blob:; "
    "connect-src 'self' http://ipc.localhost; "
    "frame-src 'self' blob:; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def create_app(
    settings: Settings | None = None, database: Database | None = None, seed: bool = False
) -> FastAPI:
    settings = settings or get_settings()
    from workbench.framework.extensions import install_extensions

    install_extensions(settings)
    owns_database = database is None
    database = database or Database(settings.resolved_database_url())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        database.migrate()
        if seed:
            seed_workspace(database)
        with database.transaction() as db:
            import_existing_issues(db)
            seed_builtin(db)
        connector = _app.state.qq
        await connector.start()
        try:
            yield
        finally:
            await connector.close()
            if owns_database:
                database.close()

    from workbench.version import VERSION

    app = FastAPI(title="Agent Workbench", version=VERSION, lifespan=lifespan)
    app.state.database = database
    app.state.settings = settings
    app.state.artifacts = ArtifactStore(settings.resolved_artifact_dir())
    app.state.attachments = BlobStore(settings.resolved_attachment_dir())
    app.state.qq = QQConnector(database, settings, app.state.artifacts)
    desktop_host = f"127.0.0.1:{settings.desktop_port}" if settings.desktop_port else None
    if desktop_host:
        configured_token = settings.api_token.get_secret_value().encode()
        bridge_token = settings.desktop_bridge_token.get_secret_value().encode()
        if not configured_token or not bridge_token or secrets.compare_digest(
            configured_token, bridge_token
        ):
            raise ValueError("desktop runtime requires distinct API and bridge tokens")

    @app.middleware("http")
    async def request_boundary(request: Request, call_next):
        request.state.request_id = str(uuid4())
        if desktop_host and request.headers.get("host") != desktop_host:
            return JSONResponse({"code": "host_denied", "message": "请求主机不允许"}, 403)
        configured_token = settings.api_token.get_secret_value().encode()
        if configured_token and (desktop_host or request.url.path.startswith("/api/")):
            supplied = request.headers.get("authorization", "").encode()
            authorized = secrets.compare_digest(supplied, b"Bearer " + configured_token)
            if desktop_host and not authorized:
                cookie = request.cookies.get("mac_desktop_session", "").encode()
                authorized = secrets.compare_digest(cookie, configured_token)
            if not authorized:
                return JSONResponse({"code": "unauthorized", "message": "需要访问令牌"}, 401)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            same_origin = f"{request.url.scheme}://{request.url.netloc}"
            allowed = (
                {f"http://{desktop_host}"}
                if desktop_host
                else {same_origin, "http://127.0.0.1:5173", "http://localhost:5173"}
            )
            if origin and origin not in allowed:
                return JSONResponse({"code": "origin_denied", "message": "请求来源不允许"}, 403)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if desktop_host:
            response.headers["Content-Security-Policy"] = _DESKTOP_CSP
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError):
        return JSONResponse(
            {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
                "request_id": request.state.request_id,
            },
            status_code=exc.status,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        # Pydantic normally echoes invalid input; credentials must never be reflected.
        return JSONResponse(
            {
                "detail": [
                    {key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()
                ]
            },
            status_code=422,
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error(request: Request, _exc: IntegrityError):
        return JSONResponse(
            {
                "code": "concurrent_conflict",
                "message": "记录已变化或已有活动运行，请刷新重试",
                "request_id": request.state.request_id,
            },
            status_code=409,
        )

    @app.get("/api/health")
    def health():
        with database.transaction() as session:
            workers = session.scalar(
                select(func.count())
                .select_from(WorkerHeartbeat)
                .where(WorkerHeartbeat.last_seen > now() - 10)
            )
            from workbench.runtime.protocol import EXECUTION_PROTOCOL, incompatible_worker_count

            outdated_workers = incompatible_worker_count(session)
            channels = list_channels(session)
            ready_channels = sum(
                item["enabled"]
                and (item["has_credential"] or not item["config"]["requires_api_key"])
                for item in channels
            )
            runs = session.scalar(select(func.count()).select_from(WorkflowRun))
            active = session.scalar(
                select(func.count()).select_from(IssueRun).where(IssueRun.status == "running")
            )
        return {
            "status": "ok",
            "version": VERSION,
            "capability_authority": CAPABILITY_AUTHORITY,
            "execution_protocol": EXECUTION_PROTOCOL,
            "incompatible_workers": outdated_workers,
            "attachment_contract": 1,
            "active_workers": workers,
            "live_ready": settings.live_ready or ready_channels > 0,
            "legacy_live_ready": settings.live_ready,
            "channel_count": len(channels),
            "ready_channels": ready_channels,
            "configured_model": settings.model_name,
            "workflow_count": runs,
            "running_issue_count": active,
            "storage": "sqlite" if settings.database_url.startswith("sqlite") else "postgresql",
            "capabilities": {
                "capability_registry": True,
                "runtime_adapter_registry": True,
                "custom_task_graph": True,
                "offline_evaluation": True,
                "task_memory_delta": True,
                "rule_simulation": True,
                "agent_versions": True,
                "agent_permissions": True,
                "platform_management_tools": True,
                "library_role_auto_sync": True,
                "skill_package_import": True,
                "skill_agent_bindings": True,
                "board_activity_sort": True,
                "conversation_messages": True,
                "private_sessions": True,
                "natural_handoffs": True,
                "cross_issue_dependencies": True,
                "project_workflows": True,
                "qq_integration": True,
                "model_api": True,
                "streaming": True,
                "task_memory": True,
                "context_source_recall": True,
                "codex_executor": True,
                "attachment_search": True,
                "independent_engineering": True,
                "durable_worker": True,
                "context_audit": True,
                "negotiation_simulation": True,
                "mcp": False,
                "arbitrary_code": False,
            },
        }

    for router in (
        catalog_router,
        assurance_router,
        attachment_router,
        capability_router,
        permission_router,
        skill_router,
        channel_router,
        issue_router,
        runtime_router,
        delivery_router,
        experiment_router,
        evaluation_router,
        conversation_router,
        memory_router,
        resource_router,
        scenario_router,
        project_router,
        project_workflow_router,
        qq_router,
        experiment_center_router,
    ):
        app.include_router(router, prefix="/api")
    if desktop_host:
        app.include_router(desktop_router, prefix="/api")
    app.add_middleware(RequestBodyLimit)
    frontend = PROJECT_ROOT / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app(seed=False)
