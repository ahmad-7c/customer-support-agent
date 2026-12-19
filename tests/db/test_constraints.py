from typing import Any

import pytest

from tests.db.helpers import (
    make_address,
    make_customer,
    make_order,
    make_order_graph,
    make_product,
)

pytestmark = pytest.mark.integration


def _rejects(session: Any, *rows: Any) -> None:
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        session.add_all(list(rows))
        session.flush()


def _customer_and_address(session: Any) -> tuple[Any, Any]:
    customer = make_customer()
    address = make_address(customer)
    session.add_all([customer, address])
    session.flush()
    return customer, address


def test_negative_product_price_rejected(session: Any) -> None:
    _rejects(session, make_product(price_cents=-1))


def test_duplicate_sku_rejected(session: Any) -> None:
    _rejects(session, make_product(sku="DUP-1"), make_product(sku="DUP-1"))


def test_bad_currency_length_rejected(session: Any) -> None:
    _rejects(session, make_product(currency="US"))


def test_duplicate_email_rejected(session: Any) -> None:
    _rejects(
        session,
        make_customer(email="same@example.com"),
        make_customer(email="same@example.com"),
    )


def test_uppercase_email_rejected(session: Any) -> None:
    _rejects(session, make_customer(email="Loud@Example.com"))


def test_reserved_more_than_on_hand_rejected(session: Any) -> None:
    from support_agent.db.models import Inventory

    product = make_product()
    session.add(product)
    session.flush()
    _rejects(session, Inventory(product_id=product.id, quantity_on_hand=2, quantity_reserved=3))


def test_negative_on_hand_rejected(session: Any) -> None:
    from support_agent.db.models import Inventory

    product = make_product()
    session.add(product)
    session.flush()
    _rejects(session, Inventory(product_id=product.id, quantity_on_hand=-1, quantity_reserved=0))


def test_zero_order_item_quantity_rejected(session: Any) -> None:
    from support_agent.db.models import OrderItem

    _, _, product, order = make_order_graph(session)
    _rejects(
        session,
        OrderItem(order_id=order.id, product_id=product.id, quantity=0, unit_price_cents=100),
    )


def test_duplicate_product_in_same_order_rejected(session: Any) -> None:
    from support_agent.db.models import OrderItem

    _, _, product, order = make_order_graph(session)
    _rejects(
        session,
        OrderItem(order_id=order.id, product_id=product.id, quantity=1, unit_price_cents=100),
        OrderItem(order_id=order.id, product_id=product.id, quantity=2, unit_price_cents=100),
    )


@pytest.mark.parametrize(
    "number", ["ORD-12345", "ORD-1234567", "ord-123456", "ORD-12345A", "123456"]
)
def test_bad_order_number_format_rejected(session: Any, number: str) -> None:
    customer, address = _customer_and_address(session)
    _rejects(session, make_order(customer, address, order_number=number))


def test_total_must_equal_subtotal_plus_shipping(session: Any) -> None:
    customer, address = _customer_and_address(session)
    _rejects(session, make_order(customer, address, total_cents=9999))


def test_invalid_order_status_rejected(session: Any) -> None:
    customer, address = _customer_and_address(session)
    _rejects(session, make_order(customer, address, status="teleported"))


def test_refund_amount_zero_rejected(session: Any) -> None:
    from support_agent.db.models import Refund

    _, _, _, order = make_order_graph(session)
    _rejects(session, Refund(order_id=order.id, amount_cents=0, status="pending", reason="x"))


def test_duplicate_tracking_number_rejected(session: Any) -> None:
    from support_agent.db.models import Shipment

    _, _, _, order = make_order_graph(session)
    _rejects(
        session,
        Shipment(order_id=order.id, carrier="UPS", tracking_number="TRK1", status="in_transit"),
        Shipment(order_id=order.id, carrier="UPS", tracking_number="TRK1", status="in_transit"),
    )


def test_invalid_shipment_status_rejected(session: Any) -> None:
    from support_agent.db.models import Shipment

    _, _, _, order = make_order_graph(session)
    _rejects(
        session,
        Shipment(order_id=order.id, carrier="UPS", tracking_number="TRK2", status="lost_at_sea"),
    )
