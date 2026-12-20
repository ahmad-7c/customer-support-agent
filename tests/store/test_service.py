"""StoreService read models expose only customer-safe fields."""

import re
from typing import Any

import pytest

from tests.db.helpers import make_customer, make_order_graph, make_product

pytestmark = pytest.mark.integration


def _service(session: Any) -> Any:
    from support_agent.store.service import StoreService

    return StoreService(session)


def _order_with_item_and_shipment(session: Any) -> tuple[Any, Any, Any]:
    from support_agent.db.models import OrderItem, Shipment

    customer, address, product, order = make_order_graph(session)
    session.add(OrderItem(order=order, product_id=product.id, quantity=2, unit_price_cents=2500))
    session.add(Shipment(order=order, carrier="UPS", tracking_number="TRK-1", status="in_transit"))
    session.flush()
    return customer, address, order


def test_get_order_returns_items_and_shipments(session: Any) -> None:
    _, _, order = _order_with_item_and_shipment(session)
    out = _service(session).get_order(order.order_number)
    assert out.order_number == order.order_number
    assert out.status == "paid"
    assert out.total_cents == 5500
    assert out.items[0].quantity == 2
    assert out.shipments[0].tracking_number == "TRK-1"
    assert out.ship_to_city == "Testville"
    assert out.ship_to_country == "US"


def test_order_out_contains_no_pii_or_internal_ids(session: Any) -> None:
    customer, address, order = _order_with_item_and_shipment(session)
    dumped = _service(session).get_order(order.order_number).model_dump_json()
    assert "@" not in dumped
    assert customer.email not in dumped
    assert re.sub(r"\D", "", customer.phone) not in re.sub(
        r"\D", "", dumped.replace(order.order_number, "")
    )
    assert address.line1 not in dumped
    assert str(customer.id) not in dumped
    assert str(order.id) not in dumped
    assert str(address.id) not in dumped


def test_order_out_fields_are_whitelisted() -> None:
    from support_agent.store.schemas import OrderItemOut, OrderOut, ProductOut, ShipmentOut

    assert set(OrderOut.model_fields) == {
        "order_number",
        "status",
        "created_at",
        "currency",
        "subtotal_cents",
        "shipping_cents",
        "total_cents",
        "items",
        "shipments",
        "ship_to_city",
        "ship_to_country",
    }
    assert set(ProductOut.model_fields) == {"sku", "name", "price_cents", "currency", "in_stock"}
    assert set(OrderItemOut.model_fields) == {"sku", "name", "quantity", "unit_price_cents"}
    assert {"carrier", "tracking_number", "status"} <= set(ShipmentOut.model_fields)


def test_get_order_unknown_raises(session: Any) -> None:
    from support_agent.store.errors import OrderNotFound

    with pytest.raises(OrderNotFound):
        _service(session).get_order("ORD-999999")


def test_get_shipments_and_returns(session: Any) -> None:
    from support_agent.db.models import Return

    _, _, order = _order_with_item_and_shipment(session)
    item = order.items[0]
    session.add(Return(order_item_id=item.id, quantity=1, reason="too big", status="requested"))
    session.flush()
    svc = _service(session)
    assert [s.carrier for s in svc.get_shipments(order.order_number)] == ["UPS"]
    returns = svc.get_returns(order.order_number)
    assert len(returns) == 1
    assert returns[0].status == "requested"


def test_get_shipments_unknown_order_raises(session: Any) -> None:
    from support_agent.store.errors import OrderNotFound

    with pytest.raises(OrderNotFound):
        _service(session).get_shipments("ORD-999999")


def test_list_products_active_only_and_stock_flag(session: Any) -> None:
    from support_agent.db.models import Inventory

    live = make_product(sku="LIVE-1")
    gone = make_product(sku="GONE-1", active=False)
    session.add_all([live, gone])
    session.flush()
    session.add(Inventory(product_id=live.id, quantity_on_hand=3, quantity_reserved=0))
    session.flush()
    svc = _service(session)
    skus = {p.sku: p for p in svc.list_products()}
    assert "LIVE-1" in skus
    assert "GONE-1" not in skus
    assert skus["LIVE-1"].in_stock is True
    assert "GONE-1" in {p.sku for p in svc.list_products(active_only=False)}


def test_product_without_available_stock_is_out_of_stock(session: Any) -> None:
    from support_agent.db.models import Inventory

    product = make_product(sku="EMPTY-1")
    session.add(product)
    session.flush()
    session.add(Inventory(product_id=product.id, quantity_on_hand=2, quantity_reserved=2))
    session.flush()
    assert _service(session).get_product("EMPTY-1").in_stock is False


def test_get_product_unknown_raises(session: Any) -> None:
    from support_agent.store.errors import ProductNotFound

    with pytest.raises(ProductNotFound):
        _service(session).get_product("NOPE")


def test_customer_builder_still_available() -> None:
    assert make_customer().email.endswith("@example.com")
