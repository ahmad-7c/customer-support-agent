"""The demo storefront page and the widget files: public static content with no data or secret."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from support_agent.api.admin_routes import CONTENT_SECURITY_POLICY

STATIC_DIR = Path(__file__).parent.parent / "api" / "static" / "storefront"
HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    # The widget is a script other sites may embed; the page itself must not be framed.
    "Cache-Control": "no-cache",
}

router = APIRouter(include_in_schema=False)


def _file(name: str, media_type: str) -> FileResponse:
    return FileResponse(STATIC_DIR / name, media_type=media_type, headers=HEADERS)


@router.get("/")
def storefront() -> FileResponse:
    return _file("index.html", "text/html; charset=utf-8")


@router.get("/widget.js")
def widget_script() -> FileResponse:
    return _file("widget.js", "text/javascript; charset=utf-8")


@router.get("/widget.css")
def widget_styles() -> FileResponse:
    return _file("widget.css", "text/css; charset=utf-8")
