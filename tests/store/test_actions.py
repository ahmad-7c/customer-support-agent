"""Business rules for the write actions (called only by the approvals service)."""

from typing import Any

import pytest

from tests.db.helpers import make_address, make_customer, make_order

pytestmark = pytest.mark.integration


def _order(session: Any, **overrides: Any) -> Any:
    customer = make_customer()
    address = make_address(customer)
    order = make_order(customer, address, **overrides)
    session.add_all([customer, address, order])
    session.flush()
    return order


@pytest.mark.parametrize("status", ["pending", "paid", "processing"])
def test_cancel_allowed_before_shipping(session: Any, status: str) -> None:
    from support_agent.store.actions import cancel_order

    order = _order(session, status=status)
    cancel_order(session, order.order_number)
    session.refresh(order)
    assert order.status == "cancelled"


@pytest.mark.parametrize("status", ["shipped", "delivered", "cancelled", "refunded"])
def test_cancel_rejected_otherwise(session: Any, status: str) -> None:
    from support_agent.store.actions import cancel_order
    from support_agent.store.errors import ActionNotAllowed

    order = _order(session, status=status)
    with pytest.raises(ActionNotAllowed):
        cancel_order(session, order.order_number)
    session.refresh(order)
    assert order.status == status


def test_cancel_unknown_order(session: Any) -> None:
    from support_agent.store.actions import cancel_order
    from support_agent.store.errors import OrderNotFound

    with pytest.raises(OrderNotFound):
        cancel_order(session, "ORD-999999")


def test_partial_refund_creates_processed_refund(session: Any) -> None:
    from support_agent.db.models import Refund
    from support_agent.store.actions import issue_refund

    order = _order(session, status="delivered")
    issue_refund(session, order.order_number, 1000, "damaged")
    refunds = session.query(Refund).filter_by(order_id=order.id).all()
    assert [(r.amount_cents, r.status, r.reason) for r in refunds] == [
        (1000, "processed", "damaged")
    ]
    session.refresh(order)
    assert order.status == "delivered"


def test_partial_then_full_refund_marks_order_refunded(session: Any) -> None:
    from support_agent.store.actions import issue_refund

    order = _order(session, status="delivered")
    issue_refund(session, order.order_number, 1000, "part")
    issue_refund(session, order.order_number, 4500, "rest")
    session.refresh(order)
    assert order.status == "refunded"


def test_refund_over_total_rejected(session: Any) -> None:
    from support_agent.store.actions import issue_refund
    from support_agent.store.errors import ActionNotAllowed

    order = _order(session, status="delivered")
    with pytest.raises(ActionNotAllowed):
        issue_refund(session, order.order_number, 5501, "too much")


def test_cumulative_refund_over_total_rejected(session: Any) -> None:
    from support_agent.store.actions import issue_refund
    from support_agent.store.errors import ActionNotAllowed

    order = _order(session, status="delivered")
    issue_refund(session, order.order_number, 5000, "first")
    with pytest.raises(ActionNotAllowed):
        issue_refund(session, order.order_number, 501, "second")


def test_approved_refunds_count_toward_limit(session: Any) -> None:
    from support_agent.db.models import Refund
    from support_agent.store.actions import issue_refund
    from support_agent.store.errors import ActionNotAllowed

    order = _order(session, status="delivered")
    session.add(Refund(order_id=order.id, amount_cents=5000, status="approved", reason="x"))
    session.flush()
    with pytest.raises(ActionNotAllowed):
        issue_refund(session, order.order_number, 501, "over")


@pytest.mark.parametrize("amount", [0, -1])
def test_refund_non_positive_rejected(session: Any, amount: int) -> None:
    from support_agent.store.actions import issue_refund
    from support_agent.store.errors import ActionNotAllowed

    order = _order(session, status="delivered")
    with pytest.raises(ActionNotAllowed):
        issue_refund(session, order.order_number, amount, "bad")


def test_address_change_creates_new_address_and_points_order(session: Any) -> None:
    from support_agent.db.models import Address
    from support_agent.store.actions import change_shipping_address

    order = _order(session, status="paid")
    old_id = order.shipping_address_id
    change_shipping_address(session, order.order_number, "9 New Road", "Newtown", "99999", "GB")
    session.refresh(order)
    assert order.shipping_address_id != old_id
    new = session.get(Address, order.shipping_address_id)
    assert (new.line1, new.city, new.postal_code, new.country) == (
        "9 New Road",
        "Newtown",
        "99999",
        "GB",
    )
    assert new.customer_id == order.customer_id
    assert session.get(Address, old_id) is not None


@pytest.mark.parametrize("status", ["shipped", "delivered", "cancelled", "refunded"])
def test_address_change_rejected_after_shipping(session: Any, status: str) -> None:
    from support_agent.store.actions import change_shipping_address
    from support_agent.store.errors import ActionNotAllowed

    order = _order(session, status=status)
    old_id = order.shipping_address_id
    with pytest.raises(ActionNotAllowed):
        change_shipping_address(session, order.order_number, "9 New Road", "Newtown", "99999", "GB")
    session.refresh(order)
    assert order.shipping_address_id == old_id
