"""/admin routes: token required, approve/reject once, transcript, human reply, resolve, UI."""

import re
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr

from tests.approvals.conftest import Shop, shop, world  # noqa: F401

pytestmark = pytest.mark.integration

TOKEN = "test-admin-token-123"  # noqa: S105 - fake test value
AUTH = {"X-Admin-Token": TOKEN}
MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def client(shop: Shop) -> Iterator[Any]:  # noqa: F811
    from fastapi.testclient import TestClient

    from support_agent.api.deps import get_db_session
    from support_agent.api.main import app
    from support_agent.config import Settings, get_settings

    def _session() -> Iterator[Any]:
        with shop.factory() as db:
            yield db

    def _settings() -> Settings:
        return Settings(
            database_url=SecretStr("postgresql+psycopg://x:y@localhost/z_test"),
            admin_api_token=SecretStr(TOKEN),
            _env_file=None,
        )

    app.dependency_overrides[get_db_session] = _session
    app.dependency_overrides[get_settings] = _settings
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _escalation(shop: Shop, conv: str, status: str = "open") -> None:  # noqa: F811
    shop.world.execute(
        "INSERT INTO escalations (id, conversation_id, reason, status)"
        " VALUES (:i, :c, 'customer_request', :s)",
        i=str(uuid.uuid4()),
        c=conv,
        s=status,
    )
    shop.world.execute("UPDATE conversations SET status = 'escalated' WHERE id = :c", c=conv)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/admin/approvals"),
        ("post", f"/admin/approvals/{MISSING}/approve"),
        ("post", f"/admin/approvals/{MISSING}/reject"),
        ("get", "/admin/escalations"),
        ("get", f"/admin/conversations/{MISSING}"),
        ("post", f"/admin/conversations/{MISSING}/reply"),
        ("post", f"/admin/conversations/{MISSING}/resolve"),
    ],
)
def test_every_admin_route_needs_the_token(client: Any, method: str, path: str) -> None:
    assert getattr(client, method)(path).status_code == 401
    assert getattr(client, method)(path, headers={"X-Admin-Token": "wrong"}).status_code == 401


def test_list_pending_approvals(client: Any, shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    pending = shop.pending(conv, shop.order(), "cancellation")
    r = client.get("/admin/approvals?status=pending", headers=AUTH)
    assert r.status_code == 200
    assert [item["id"] for item in r.json()] == [pending]
    assert r.json()[0]["kind"] == "cancellation"
    assert client.get("/admin/approvals?status=rejected", headers=AUTH).json() == []


def test_list_with_unknown_status_is_422(client: Any) -> None:
    assert client.get("/admin/approvals?status=bogus", headers=AUTH).status_code == 422


def test_approve_executes_and_second_approve_is_409(client: Any, shop: Shop) -> None:  # noqa: F811
    order = shop.order(status="paid")
    request_id = shop.pending(shop.conversation(), order, "cancellation")
    url = f"/admin/approvals/{request_id}/approve"
    r = client.post(url, headers=AUTH, json={"decided_by": "alice"})
    assert r.status_code == 200
    assert r.json()["status"] == "executed"
    assert shop.order_status(order) == "cancelled"
    assert client.post(url, headers=AUTH, json={"decided_by": "alice"}).status_code == 409


def test_approving_an_impossible_action_reports_failed(client: Any, shop: Shop) -> None:  # noqa: F811
    order = shop.order(status="shipped")
    request_id = shop.pending(shop.conversation(), order, "cancellation")
    r = client.post(
        f"/admin/approvals/{request_id}/approve", headers=AUTH, json={"decided_by": "alice"}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "failed"
    assert shop.order_status(order) == "shipped"


def test_reject_flow(client: Any, shop: Shop) -> None:  # noqa: F811
    order = shop.order(status="paid")
    request_id = shop.pending(shop.conversation(), order, "cancellation")
    url = f"/admin/approvals/{request_id}/reject"
    body = {"decided_by": "bob", "note": "outside policy"}
    r = client.post(url, headers=AUTH, json=body)
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"
    assert shop.order_status(order) == "paid"
    assert client.post(url, headers=AUTH, json=body).status_code == 409
    approve = f"/admin/approvals/{request_id}/approve"
    assert client.post(approve, headers=AUTH, json={"decided_by": "bob"}).status_code == 409


def test_unknown_request_is_404(client: Any) -> None:
    for action, body in (
        ("approve", {"decided_by": "a"}),
        ("reject", {"decided_by": "a", "note": "n"}),
    ):
        r = client.post(f"/admin/approvals/{MISSING}/{action}", headers=AUTH, json=body)
        assert r.status_code == 404


def test_bad_ids_and_bodies_are_422(client: Any, shop: Shop) -> None:  # noqa: F811
    request_id = shop.pending(shop.conversation(), shop.order(), "cancellation")
    url = f"/admin/approvals/{request_id}/approve"
    assert (
        client.post(
            "/admin/approvals/not-a-uuid/approve", headers=AUTH, json={"decided_by": "a"}
        ).status_code
        == 422
    )
    assert client.post(url, headers=AUTH, json={}).status_code == 422
    assert client.post(url, headers=AUTH, json={"decided_by": ""}).status_code == 422
    assert client.post(url, headers=AUTH, json={"decided_by": "x" * 65}).status_code == 422
    assert shop.request_row(request_id).status == "pending"


def test_list_open_escalations(client: Any, shop: Shop) -> None:  # noqa: F811
    open_conv, done_conv = shop.conversation(), shop.conversation()
    _escalation(shop, open_conv)
    _escalation(shop, done_conv, status="resolved")
    r = client.get("/admin/escalations?status=open", headers=AUTH)
    assert r.status_code == 200
    assert [e["conversation_id"] for e in r.json()] == [open_conv]
    assert r.json()[0]["reason"] == "customer_request"


def test_transcript_has_raw_messages_in_order(client: Any, shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    for role, text in (("customer", "my email is a@example.com"), ("assistant", "Hello")):
        shop.world.execute(
            "INSERT INTO messages (id, conversation_id, role, content) VALUES (:i, :c, :r, :t)",
            i=str(uuid.uuid4()),
            c=conv,
            r=role,
            t=text,
        )
    r = client.get(f"/admin/conversations/{conv}", headers=AUTH)
    assert r.status_code == 200
    assert [(m["role"], m["content"]) for m in r.json()["messages"]] == [
        ("customer", "my email is a@example.com"),
        ("assistant", "Hello"),
    ]
    assert client.get(f"/admin/conversations/{MISSING}", headers=AUTH).status_code == 404
    assert client.get("/admin/conversations/nope", headers=AUTH).status_code == 422


def test_human_reply_is_stored_as_human_agent(client: Any, shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    _escalation(shop, conv)
    r = client.post(
        f"/admin/conversations/{conv}/reply",
        headers=AUTH,
        json={"author": "alice", "text": "Sorry about that, fixing it now."},
    )
    assert r.status_code in (200, 201)
    rows = shop.world.rows("SELECT role, content FROM messages WHERE conversation_id = :c", c=conv)
    assert [tuple(x) for x in rows] == [("human_agent", "Sorry about that, fixing it now.")]


def test_human_reply_validation(client: Any, shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    url = f"/admin/conversations/{conv}/reply"
    assert client.post(url, headers=AUTH, json={"author": "a", "text": ""}).status_code == 422
    assert client.post(url, headers=AUTH, json={"author": "", "text": "hi"}).status_code == 422
    assert (
        client.post(url, headers=AUTH, json={"author": "x" * 65, "text": "hi"}).status_code == 422
    )
    missing = f"/admin/conversations/{MISSING}/reply"
    assert client.post(missing, headers=AUTH, json={"author": "a", "text": "hi"}).status_code == 404


def test_resolve_closes_escalations_and_reopens_the_chat(client: Any, shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    _escalation(shop, conv)
    r = client.post(f"/admin/conversations/{conv}/resolve", headers=AUTH)
    assert r.status_code == 200
    assert shop.world.scalar("SELECT status FROM conversations WHERE id = :c", c=conv) == "open"
    row = shop.world.rows("SELECT status, resolved_at FROM escalations")[0]
    assert row[0] == "resolved" and row[1] is not None
    assert client.get("/admin/escalations?status=open", headers=AUTH).json() == []
    assert client.post(f"/admin/conversations/{MISSING}/resolve", headers=AUTH).status_code == 404


def test_admin_ui_is_served_with_a_strict_csp(client: Any) -> None:
    r = client.get("/admin/ui")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", r.text, flags=re.S)
    assert scripts, "the page must load a script"
    for attrs, body in scripts:
        assert "src=" in attrs and body.strip() == ""  # no inline script
    assert TOKEN not in r.text


def test_admin_ui_script_never_uses_innerhtml(client: Any) -> None:
    html = client.get("/admin/ui").text
    srcs = re.findall(r'<script[^>]*\bsrc="([^"]+)"', html)
    assert srcs
    for src in srcs:
        js = client.get(src)
        assert js.status_code == 200
        assert "innerHTML" not in js.text
        assert "outerHTML" not in js.text and "document.write" not in js.text
        assert "eval(" not in js.text


def test_admin_json_is_never_cached(client: Any, shop: Shop) -> None:  # noqa: F811
    """Transcripts hold raw customer PII: browsers and proxies must not keep a copy."""
    conv = shop.conversation()
    for path in ("/admin/approvals", "/admin/escalations", f"/admin/conversations/{conv}"):
        r = client.get(path, headers=AUTH)
        assert r.status_code == 200
        assert r.headers.get("cache-control") == "no-store"
