import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI, Request, Response

from app.api.agent import router as agent_router
from app.api.analytics import router as analytics_router
from app.api.approvals import router as approvals_router
from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.catalog import router as catalog_router
from app.api.health import router as health_router
from app.api.inventory import router as inventory_router
from app.api.jobs import router as jobs_router
from app.api.knowledge import router as knowledge_router
from app.api.notifications import router as notifications_router
from app.api.orders import router as orders_router
from app.api.permissions import router as permissions_router
from app.api.price_changes import router as price_changes_router
from app.api.promotions import router as promotions_router
from app.api.refunds import router as refunds_router
from app.api.sandbox import router as sandbox_router
from app.api.search import router as search_router
from app.core.clock import BusinessClock
from app.core.config import AppSettings
from app.core.db import create_database_engine, create_session_factory
from app.core.errors import register_error_handlers
from app.core.telemetry import (
    bind_trace_id,
    configure_optional_telemetry,
    get_trace_id,
    log_json_event,
    reset_trace_id,
)
from app.mcp_server.server import create_mcp_asgi_dispatcher, create_mcp_server

http_logger = logging.getLogger("commerce_agent.http")


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    settings = AppSettings.load()
    application.state.settings = settings
    application.state.clock = BusinessClock(settings.sandbox_business_date)
    configure_optional_telemetry(settings)
    if settings.database_url:
        engine = create_database_engine(settings.database_url)
        application.state.database_engine = engine
        application.state.session_factory = create_session_factory(engine)
    mcp_server = create_mcp_server(streamable_http_path="/")
    application.state.mcp_subapp = mcp_server.streamable_http_app()
    try:
        async with mcp_server.session_manager.run():
            yield
    finally:
        if hasattr(application.state, "mcp_subapp"):
            del application.state.mcp_subapp
        active_engine = getattr(application.state, "database_engine", None)
        if active_engine is not None:
            await active_engine.dispose()
            del application.state.database_engine
        if hasattr(application.state, "session_factory"):
            del application.state.session_factory
        if hasattr(application.state, "settings"):
            del application.state.settings
        if hasattr(application.state, "clock"):
            del application.state.clock


app = FastAPI(title="CommerceAgent Backend", lifespan=lifespan)
register_error_handlers(app)


@app.middleware("http")
async def trace_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    token = bind_trace_id(request.headers.get("X-Trace-Id"))
    started = perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        trace_id = get_trace_id()
        if trace_id:
            response.headers["X-Trace-Id"] = trace_id
        return response
    finally:
        elapsed_ms = int((perf_counter() - started) * 1000)
        log_json_event(
            http_logger,
            logging.INFO,
            "http_request",
            method=request.method,
            path=request.url.path,
            status_code=status_code,
            duration_ms=elapsed_ms,
        )
        reset_trace_id(token)
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(catalog_router)
app.include_router(inventory_router)
app.include_router(price_changes_router)
app.include_router(orders_router)
app.include_router(refunds_router)
app.include_router(promotions_router)
app.include_router(analytics_router)
app.include_router(approvals_router)
app.include_router(jobs_router)
app.include_router(knowledge_router)
app.include_router(notifications_router)
app.include_router(agent_router)
app.include_router(audit_router)
app.include_router(permissions_router)
app.include_router(sandbox_router)
app.include_router(search_router)

_mcp_dispatcher = create_mcp_asgi_dispatcher(
    get_subapp=lambda app_obj: getattr(getattr(app_obj, "state", None), "mcp_subapp", None),
    get_session_factory=lambda app_obj: getattr(
        getattr(app_obj, "state", None), "session_factory", None
    ),
    get_settings=lambda app_obj: (
        getattr(getattr(app_obj, "state", None), "settings", None) or AppSettings.load()
    ),
)
app.mount("/mcp", _mcp_dispatcher)
