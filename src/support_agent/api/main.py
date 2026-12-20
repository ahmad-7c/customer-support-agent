"""FastAPI application entry point.

Run locally:  uv run uvicorn support_agent.api.main:app --reload
Set `API_DOCS_ENABLED=true` in `.env` to get the interactive docs at /docs.
The staff admin page (approvals, escalations, human replies) is at /admin/ui.
"""

from fastapi import FastAPI

from support_agent.api.admin_routes import router as admin_router
from support_agent.api.admin_routes import ui_router as admin_ui_router
from support_agent.api.store_routes import router as store_router
from support_agent.config import ApiSettings


def create_app(*, docs_enabled: bool) -> FastAPI:
    """Docs are off unless enabled: they list every admin route for anyone who asks."""
    application = FastAPI(
        title="Customer Support Agent",
        version="0.1.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    application.include_router(store_router)
    application.include_router(admin_router)
    application.include_router(admin_ui_router)

    @application.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        """Liveness check. Deliberately touches nothing external, so it is fast and can't leak."""
        return {"status": "ok"}

    return application


app = create_app(docs_enabled=ApiSettings().api_docs_enabled)
