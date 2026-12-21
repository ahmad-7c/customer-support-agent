"""The demo storefront and the embeddable widget: static, CSP-locked, no dangerous DOM calls."""

import re

import pytest

from tests.channels.conftest import Web, make_settings
from tests.conversations.conftest import world  # noqa: F401

pytestmark = pytest.mark.integration

FORBIDDEN_JS = [
    "innerHTML",
    "outerHTML",
    "document.write",
    "eval(",
    "new Function",
    "insertAdjacentHTML",
]


@pytest.mark.parametrize(
    ("path", "media_type"),
    [("/", "text/html"), ("/widget.js", "text/javascript"), ("/widget.css", "text/css")],
)
def test_static_files_are_served_with_a_strict_csp(web: Web, path: str, media_type: str) -> None:
    response = web.client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"


def test_storefront_is_harbor_and_pine_and_embeds_the_widget(web: Web) -> None:
    html = web.client.get("/").text
    assert "Harbor" in html and "Pine" in html
    assert 'src="/widget.js"' in html
    assert "/widget.css" in html


def test_storefront_has_no_inline_script_or_handlers(web: Web) -> None:
    html = web.client.get("/").text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert not re.search(r"\son\w+\s*=", html)
    assert "style=" not in html


def test_widget_never_writes_html_or_evals(web: Web) -> None:
    js = web.client.get("/widget.js").text
    for banned in FORBIDDEN_JS:
        assert banned not in js, banned


def test_widget_generates_a_random_client_id_and_remembers_it(web: Web) -> None:
    js = web.client.get("/widget.js").text
    assert "crypto.getRandomValues" in js
    assert "localStorage" in js
    assert "Math.random" not in js


def test_widget_talks_to_the_chat_api_and_renders_text_safely(web: Web) -> None:
    js = web.client.get("/widget.js").text
    assert "/chat" in js and "/chat/history" in js
    assert "textContent" in js
    assert "X-Client-Id" in js
    assert "client_id=" not in js  # never in a URL (access logs, Referer)


def test_unknown_static_name_is_404_and_no_path_traversal(web: Web) -> None:
    assert web.client.get("/widget.py").status_code == 404
    assert web.client.get("/static/../config.py").status_code == 404


def test_admin_ui_still_works_alongside_the_storefront(web: Web) -> None:
    assert web.client.get("/admin/ui").status_code == 200
    assert web.client.get("/health").json() == {"status": "ok"}


def test_settings_defaults_for_web_chat() -> None:
    settings = make_settings()
    assert settings.cors_origins == []
    assert settings.web_rate_limit_per_minute == 20
