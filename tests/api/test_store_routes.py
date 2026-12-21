"""/store routes: admin token required, read-only, safe fields only."""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr

from tests.db.helpers import make_order_graph, make_product

pytestmark = pytest.mark.integration

TOKEN = "test-admin-token-123"  # noqa: S105 - fake test value


def _client(session: Any, token: str | None = TOKEN) -> Any:
    from fastapi.testclient import TestClient

    from support_agent.api.deps import get_db_session
    from support_agent.api.main import app
    from support_agent.config import Settings, get_settings

    def _session() -> Iterator[Any]:
        yield session

    def _settings() -> Settings:
        return Settings(
            database_url=SecretStr("postgresql+psycopg://x:y@localhost/z_test"),
            admin_api_token=SecretStr(token) if token else None,
            _env_file=None,
        )

    app.dependency_overrides[get_db_session] = _session
    app.dependency_overrides[get_settings] = _settings
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear_overrides() -> Iterator[None]:
    yield
    from support_agent.api.main import app

    app.dependency_overrides.clear()


AUTH = {"X-Admin-Token": TOKEN}


def test_settings_has_optional_admin_token() -> None:
    from support_agent.config import Settings

    s = Settings(database_url=SecretStr("postgresql+psycopg://x:y@h/d_test"), _env_file=None)
    assert s.admin_api_token is None


def test_missing_token_is_401(session: Any) -> None:
    assert _client(session).get("/store/products").status_code == 401


def test_wrong_token_is_401(session: Any) -> None:
    r = _client(session).get("/store/products", headers={"X-Admin-Token": "nope"})
    assert r.status_code == 401


def test_unset_server_token_is_503(session: Any) -> None:
    r = _client(session, token=None).get("/store/products", headers=AUTH)
    assert r.status_code == 503
    assert "disabled" in r.json()["detail"]


def test_list_products(session: Any) -> None:
    session.add(make_product(sku="ROUTE-1"))
    session.flush()
    r = _client(session).get("/store/products", headers=AUTH)
    assert r.status_code == 200
    assert "ROUTE-1" in [p["sku"] for p in r.json()]


def test_get_product_and_404(session: Any) -> None:
    session.add(make_product(sku="ROUTE-2"))
    session.flush()
    client = _client(session)
    assert client.get("/store/products/ROUTE-2", headers=AUTH).json()["sku"] == "ROUTE-2"
    assert client.get("/store/products/NOPE", headers=AUTH).status_code == 404


def test_get_order_is_safe_and_404_for_unknown(session: Any) -> None:
    customer, address, _, order = make_order_graph(session)
    client = _client(session)
    r = client.get(f"/store/orders/{order.order_number}", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["order_number"] == order.order_number
    assert customer.email not in r.text
    assert address.line1 not in r.text
    assert client.get("/store/orders/ORD-999999", headers=AUTH).status_code == 404


def test_order_requires_token(session: Any) -> None:
    _, _, _, order = make_order_graph(session)
    assert _client(session).get(f"/store/orders/{order.order_number}").status_code == 401


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
@pytest.mark.parametrize(
    "path", ["/store/products", "/store/products/X", "/store/orders/ORD-000001"]
)
def test_no_write_routes(session: Any, method: str, path: str) -> None:
    r = getattr(_client(session), method)(path, headers=AUTH)
    assert r.status_code == 405


def test_empty_token_header_is_401(session: Any) -> None:
    r = _client(session).get("/store/products", headers={"X-Admin-Token": ""})
    assert r.status_code == 401


@pytest.mark.parametrize("bad", ["ORD-1", "ord-000001", "ORD-0000011", "x' OR '1'='1"])
def test_malformed_order_number_is_422(session: Any, bad: str) -> None:
    r = _client(session).get(f"/store/orders/{bad}", headers=AUTH)
    assert r.status_code == 422


def test_overlong_sku_is_422(session: Any) -> None:
    r = _client(session).get("/store/products/" + "A" * 65, headers=AUTH)
    assert r.status_code == 422
