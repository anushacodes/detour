"""FastAPI application factory, request ID middleware, and health endpoints."""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from detour.config import Settings, load_settings
from detour.observability.logging import configure_logging, get_logger, request_id_var

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOGGER = get_logger("detour.api")


def _resolve_request_id(raw_header: str | None) -> str:
    if raw_header is not None:
        candidate = raw_header.strip()
        if _REQUEST_ID_RE.fullmatch(candidate):
            return candidate
    return str(uuid4())


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application instance.

    Accepts `settings=None` so ASGI servers (e.g. `uvicorn ... --factory`) can
    construct the app and validate environment variables at process startup.
    """
    resolved_settings = settings if settings is not None else load_settings()
    configure_logging(resolved_settings.log_level)

    expose_docs = resolved_settings.environment in ("local", "test")
    app = FastAPI(
        title="Detour API",
        version=resolved_settings.app_version,
        openapi_url="/openapi.json" if expose_docs else None,
        docs_url="/docs" if expose_docs else None,
        redoc_url=None,
    )
    app.state.settings = resolved_settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-Id"],
    )

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _resolve_request_id(request.headers.get("X-Request-Id"))
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _LOGGER.info(
                "http request completed",
                extra={
                    "method": request.method,
                    "route": getattr(request.scope.get("route"), "path", "unmatched"),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            request_id_var.reset(token)

        response.headers["X-Request-Id"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Cache-Control", "private, no-store")
        return response

    @app.get("/health/live")
    def health_live(request: Request) -> dict[str, object]:
        """Minimal liveness probe; excludes database and optional providers."""
        return {
            "data": {
                "status": "ok",
                "service": resolved_settings.service_name,
                "environment": resolved_settings.environment,
                "version": resolved_settings.app_version,
            },
            "meta": {
                "requestId": request.state.request_id,
            },
        }

    @app.get("/health/ready")
    def health_ready(request: Request) -> JSONResponse:
        """Readiness probe; reports 503 until database and schema verification exist in T02."""
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "database_not_ready",
                    "message": "Database and schema readiness checks are not initialized yet.",
                    "requestId": request.state.request_id,
                }
            },
        )

    return app
