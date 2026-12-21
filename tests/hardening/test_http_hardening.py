"""Request size cap, security headers, brute-force protection and /ready."""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr

from tests.channels.conftest import ADMIN_TOKEN, Web, make_settings, web  # noqa: F401
from tests.conversations.conftest import world  # noqa: F401


def _client(**overrides: Any) -> Any:
    from fastapi.testclient import TestClient

    from support_agent.api.main import create_app
    from support_agent.config import get_settings

    settings = make_settings(admin_api_token=SecretStr(ADMIN_TOKEN), **overrides)
    app = create_app(docs_enabled=False, settings=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_max_request_bytes_defaults_to_one_megabyte() -> None:
    assert make_settings().max_request_bytes == 1_000_000


def test_oversized_body_is_rejected_with_413() -> None:
    client = _client(max_request_bytes=1000)
    r = client.post("/store/anything", content=b"x" * 5000)
    assert r.status_code == 413


def test_oversized_chunked_body_is_rejected_with_413() -> None:
    client = _client(max_request_bytes=1000)

    def chunks() -> Iterator[bytes]:
        for _ in range(10):
            yield b"x" * 500

    r = client.post("/store/anything", content=chunks())
    assert r.status_code == 413


def test_webhook_gets_its_own_smaller_cap_before_any_auth() -> None:
    """An unauthenticated caller must not make the server buffer 1 MB per webhook request."""
    client = _client()

    def chunks() -> Iterator[bytes]:
        for _ in range(40):  # 40 x 8 KB = 320 KB: over the webhook's 64 KB, under the global 1 MB
            yield b"x" * 8192

    for path in ("/webhooks/whatsapp", "/webhooks/whatsapp/"):
        r = client.post(path, content=chunks(), headers={"x-webhook-signature": "wrong"})
        assert r.status_code == 413


def test_small_body_is_not_rejected_for_size() -> None:
    client = _client(max_request_bytes=1000)
    assert client.post("/store/anything", content=b"x" * 100).status_code != 413


@pytest.mark.parametrize("path", ["/health", "/store/products"])
def test_security_headers_on_every_response(path: str) -> None:
    r = _client().get(path)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-frame-options"] == "DENY"


def test_storefront_may_be_framed_by_its_own_policy() -> None:
    r = _client().get("/")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "x-frame-options" not in r.headers
    assert "frame-ancestors" in r.headers.get("content-security-policy", "")


def test_admin_locks_out_after_ten_failures_even_for_the_right_token() -> None:
    client = _client()
    for _ in range(10):
        assert client.get("/store/products", headers={"X-Admin-Token": "wrong"}).status_code == 401
    blocked = client.get("/store/products", headers={"X-Admin-Token": ADMIN_TOKEN})
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


@pytest.mark.integration
def test_ipv6_lockout_covers_the_whole_slash_64() -> None:
    """One IPv6 customer line owns a /64 (2^64 addresses): rotating them must not reset it."""
    from fastapi.testclient import TestClient

    app = _client().app
    for i in range(1, 11):
        rotating = TestClient(app, client=(f"2001:db8:1:2::{i:x}", 50000))
        assert (
            rotating.get("/store/products", headers={"X-Admin-Token": "wrong"}).status_code == 401
        )
    fresh = TestClient(app, client=("2001:db8:1:2:ffff::99", 50000))
    assert fresh.get("/store/products", headers={"X-Admin-Token": ADMIN_TOKEN}).status_code == 429
    other_line = TestClient(app, client=("2001:db8:1:3::1", 50000))
    assert (
        other_line.get("/store/products", headers={"X-Admin-Token": ADMIN_TOKEN}).status_code != 429
    )


@pytest.mark.integration
def test_nine_failures_do_not_lock_out() -> None:
    client = _client()
    for _ in range(9):
        client.get("/store/products", headers={"X-Admin-Token": "wrong"})
    r = client.get("/store/products", headers={"X-Admin-Token": ADMIN_TOKEN})
    assert r.status_code != 429


@pytest.mark.integration
def test_lockout_ends_when_the_window_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    client = _client()
    for _ in range(10):
        client.get("/store/products", headers={"X-Admin-Token": "wrong"})
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 301)
    r = client.get("/store/products", headers={"X-Admin-Token": ADMIN_TOKEN})
    assert r.status_code != 429


@pytest.mark.integration
def test_successful_requests_never_count_towards_the_lockout(web: Web) -> None:  # noqa: F811
    from support_agent.api.deps import get_db_session

    client = web.make_client(admin_api_token=SecretStr(ADMIN_TOKEN))

    def _session() -> Iterator[Any]:
        with web.world.factory() as db:
            yield db

    client.app.dependency_overrides[get_db_session] = _session
    for _ in range(25):
        r = client.get("/admin/approvals", headers={"X-Admin-Token": ADMIN_TOKEN})
        assert r.status_code == 200


def test_ready_is_503_without_details_when_database_is_down() -> None:
    from support_agent.api.deps import get_db_session

    class Broken:
        def execute(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("connection refused to 10.0.0.5 password=hunter2")

    def _session() -> Iterator[Any]:
        yield Broken()

    client = _client()
    client.app.dependency_overrides[get_db_session] = _session
    r = client.get("/ready")
    assert r.status_code == 503
    assert "hunter2" not in r.text
    assert "10.0.0.5" not in r.text


@pytest.mark.integration
def test_ready_is_200_when_database_answers(web: Web) -> None:  # noqa: F811
    from support_agent.api.deps import get_db_session

    client = web.make_client()

    def _session() -> Iterator[Any]:
        with web.world.factory() as db:
            yield db

    client.app.dependency_overrides[get_db_session] = _session
    r = client.get("/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ready"}


def test_health_stays_dependency_free() -> None:
    from support_agent.api.deps import get_db_session

    def _boom() -> Iterator[Any]:
        raise RuntimeError("db must not be touched")
        yield

    client = _client()
    client.app.dependency_overrides[get_db_session] = _boom
    assert client.get("/health").json() == {"status": "ok"}
