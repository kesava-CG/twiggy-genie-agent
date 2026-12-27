"""FastAPI application for the Twiggy commerce API."""

import logging
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.formparsers import MultiPartParser
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Route
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from backend.app.api.routes import router
from backend.app.config import ConfigurationError, get_settings
from backend.app.deps import get_session_factory
from backend.app.errors import CommerceError
from backend.app.frontend import mount_frontend
from backend.app.genie.api import router as genie_router
from backend.app.genie.idempotency import IdempotencyStore
from backend.app.genie.memory import ConversationStore
from backend.app.genie.provider import build_llm_provider
from backend.app.genie.tool_journal import ToolJournal
from backend.app.genie.voice_api import router as genie_voice_router
from backend.app.mcp_server.server import create_mcp_server
from backend.app.redact import redact

logger = logging.getLogger("twiggy")


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    key: redact(value) if isinstance(value, str) else value
                    for key, value in record.args.items()
                }
            else:
                record.args = tuple(
                    redact(arg) if isinstance(arg, str) else arg for arg in record.args
                )
        if record.exc_info:
            record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


def _install_redacting_filter() -> None:
    redactor = _RedactingFilter()
    for name in ("", "twiggy", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).addFilter(redactor)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    _install_redacting_filter()
    logging.getLogger("twiggy").setLevel(logging.INFO)
    try:
        settings = get_settings()
    except ConfigurationError:
        logger.error("Commerce API configuration is invalid")
        raise
    selected = getattr(app.state, "genie_llm", None)
    selected_model = (
        settings.sarvam_model
        if settings.genie_llm_provider == "sarvam"
        else settings.gemini_model
    )
    logger.info(
        "Genie LLM provider selected: configured=%s active=%s model=%s",
        settings.genie_llm_provider,
        type(selected).__name__ if selected is not None else "none",
        selected_model if selected is not None else "none",
    )
    async with app.state.mcp_server.session_manager.run():
        try:
            yield
        finally:
            llm = getattr(app.state, "genie_llm", None)
            if llm is not None and hasattr(llm, "aclose"):
                await llm.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
    settings = get_settings()
    session_factory = get_session_factory()
    app.state.db_session_factory = session_factory
    app.state.genie_store = ConversationStore(
        ttl_minutes=settings.genie_conversation_ttl_minutes,
        max_messages=settings.genie_max_history_messages,
        session_factory=session_factory,
    )
    app.state.genie_idempotency = IdempotencyStore(
        ttl_minutes=settings.genie_idempotency_ttl_minutes,
        max_records=settings.genie_max_idempotency_records,
        session_factory=session_factory,
    )
    app.state.genie_tool_journal = ToolJournal(session_factory=session_factory)
    app.state.genie_mcp_factory = None
    app.state.genie_llm = build_llm_provider(settings)
    app.state.genie_speech = None
    upload_limit = settings.genie_voice_max_audio_bytes + (64 * 1024)
    MultiPartParser.spool_max_size = max(MultiPartParser.spool_max_size, upload_limit)
    MultiPartParser.max_part_size = max(MultiPartParser.max_part_size, upload_limit)
    app.include_router(router)
    app.include_router(genie_router)
    app.include_router(genie_voice_router)
    mcp_server = create_mcp_server(app)
    app.state.mcp_server = mcp_server
    mcp_http = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        host="0.0.0.0" if settings.app_env == "production" else "127.0.0.1",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.mcp_allowed_host_list,
            allowed_origins=settings.mcp_allowed_origin_list,
        ),
    )
    app.router.routes.append(
        Route("/mcp", endpoint=mcp_http, methods=["GET", "POST", "DELETE"])
    )

    @app.exception_handler(CommerceError)
    async def commerce_error_handler(_request: Request, exc: CommerceError) -> JSONResponse:
        content = {"detail": exc.detail}
        if exc.code:
            content["code"] = exc.code
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled error: %s", redact(f"{type(exc).__name__}: {exc}"))
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(request: Request):
        factory = getattr(request.app.state, "db_session_factory", None) or get_session_factory()
        try:
            session = factory()
            try:
                session.execute(text("SELECT 1"))
            finally:
                session.close()
        except SQLAlchemyError:
            logger.error("Readiness check failed")
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return {"status": "ready"}

    if settings.trust_proxy_headers or settings.app_env == "production":
        app.add_middleware(
            ProxyHeadersMiddleware,
            trusted_hosts=settings.forwarded_allow_ips,
        )
    if settings.app_env == "production":
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_host_list)

    mount_frontend(app)
    return app


app = create_app()
