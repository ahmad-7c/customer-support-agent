from datetime import UTC, datetime
from typing import Any

import pytest

from tests.db.helpers import make_address, make_customer, make_order, make_product

pytestmark = pytest.mark.integration


def test_create_and_read_back_relationships(session: Any) -> None:
    from support_agent.db.models import (
        Inventory,
        Order,
        OrderItem,
        Refund,
        Return,
        Shipment,
    )

    customer = make_customer()
    address = make_address(customer)
    product = make_product()
    order = make_order(customer, address)
    session.add_all([customer, address, product, order])
    session.flush()

    session.add(Inventory(product_id=product.id, quantity_on_hand=10, quantity_reserved=2))
    item = OrderItem(order_id=order.id, product_id=product.id, quantity=2, unit_price_cents=2500)
    shipment = Shipment(
        order_id=order.id,
        carrier="UPS",
        tracking_number="1Z999",
        status="in_transit",
        shipped_at=datetime.now(UTC),
    )
    session.add_all([item, shipment])
    session.flush()
    ret = Return(order_item_id=item.id, quantity=1, reason="too small", status="requested")
    session.add(ret)
    session.flush()
    session.add(
        Refund(
            order_id=order.id,
            return_id=ret.id,
            amount_cents=2500,
            status="pending",
            reason="return",
        )
    )
    session.flush()
    session.expire_all()

    loaded = session.get(Order, order.id)
    assert loaded.customer.email == customer.email
    assert loaded.shipping_address.city == "Testville"
    assert [i.quantity for i in loaded.items] == [2]
    assert [s.tracking_number for s in loaded.shipments] == ["1Z999"]
    assert loaded.id is not None
    assert loaded.created_at.tzinfo is not None


def test_deleting_order_cascades_to_items(session: Any) -> None:
    from sqlalchemy import func, select

    from support_agent.db.models import Order, OrderItem

    customer = make_customer()
    address = make_address(customer)
    product = make_product()
    order = make_order(customer, address)
    session.add_all([customer, address, product, order])
    session.flush()
    session.add(OrderItem(order_id=order.id, product_id=product.id, quantity=1, unit_price_cents=1))
    session.flush()

    session.delete(session.get(Order, order.id))
    session.flush()

    assert session.scalar(select(func.count()).select_from(OrderItem)) == 0
