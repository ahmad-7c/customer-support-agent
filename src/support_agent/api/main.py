"""FastAPI application entry point.

Run locally:  uv run uvicorn support_agent.api.main:app --reload
Set `API_DOCS_ENABLED=true` in `.env` to get the interactive docs at /docs.
The demo storefront with the chat widget is at /, the staff admin page at /admin/ui.
`/health` is liveness (touches nothing), `/ready` is readiness (the database answers).
"""

import logging
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from support_agent.api.admin_routes import router as admin_router
from support_agent.api.admin_routes import ui_router as admin_ui_router
from support_agent.api.deps import get_db_session
from support_agent.api.middleware import BodySizeLimit, SecurityHeaders
from support_agent.api.store_routes import router as store_router
from support_agent.channels.ratelimit import SlidingWindowLimiter
from support_agent.channels.storefront import router as storefront_router
from support_agent.channels.web import HISTORY_POLL_FACTOR
from support_agent.channels.web import router as web_router
from support_agent.channels.whatsapp import MAX_BODY_BYTES as WHATSAPP_MAX_BODY_BYTES
from support_agent.channels.whatsapp import WEBHOOK_PATH as WHATSAPP_WEBHOOK_PATH
from support_agent.channels.whatsapp import router as whatsapp_router
from support_agent.config import ApiSettings
from support_agent.logging_setup import configure_logging

logger = logging.getLogger(__name__)


class ChatOnlyCORS:
    """CORS for `/chat*` only: browsers on other origins may never call `/admin` or `/store`."""

    def __init__(self, app: ASGIApp, origins: list[str]) -> None:
        self._plain = app
        self._cors = CORSMiddleware(
            app,
            allow_origins=origins,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-Client-Id"],
            allow_credentials=False,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        target = self._cors if path == "/chat" or path.startswith("/chat/") else self._plain
        await target(scope, receive, send)


def create_app(*, docs_enabled: bool, settings: ApiSettings | None = None) -> FastAPI:
    """Docs are off unless enabled: they list every admin route for anyone who asks."""
    settings = settings or ApiSettings()
    configure_logging()
    application = FastAPI(
        title="Customer Support Agent",
        version="0.1.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    # Limiter state lives on the app, so two apps (or two tests) never share counters.
    per_minute = settings.web_rate_limit_per_minute
    application.state.web_limiters = {
        "chat": SlidingWindowLimiter(per_minute),
        "history": SlidingWindowLimiter(per_minute * HISTORY_POLL_FACTOR),
        "whatsapp": SlidingWindowLimiter(per_minute),
    }
    application.state.admin_failures = SlidingWindowLimiter(
        settings.admin_max_failures, window=settings.admin_lockout_seconds
    )
    application.include_router(store_router)
    application.include_router(admin_router)
    application.include_router(admin_ui_router)
    application.include_router(web_router)
    application.include_router(storefront_router)
    application.include_router(whatsapp_router)
    if settings.cors_origins:
        application.add_middleware(ChatOnlyCORS, origins=settings.cors_origins)
    # Added last = runs first: every response, even a 413, gets the security headers.
    application.add_middleware(
        BodySizeLimit,
        max_bytes=settings.max_request_bytes,
        path_limits={WHATSAPP_WEBHOOK_PATH: WHATSAPP_MAX_BODY_BYTES},
    )
    application.add_middleware(SecurityHeaders)

    @application.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        """Liveness check. Deliberately touches nothing external, so it is fast and can't leak."""
        return {"status": "ok"}

    @application.get("/ready", tags=["ops"], response_model=None)
    def ready(db: Annotated[Session, Depends(get_db_session)]) -> dict[str, str] | JSONResponse:
        """Readiness: 200 once the database answers. Errors are logged, never returned."""
        try:
            db.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001 (any failure means "not ready")
            logger.warning("readiness check failed: %s", type(exc).__name__)
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    return application


app = create_app(docs_enabled=ApiSettings().api_docs_enabled)
