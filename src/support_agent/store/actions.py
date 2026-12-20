"""Write actions with business rules. Called ONLY by the approvals service (agent-safety rule 1)."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from support_agent.db.models import Address, Order, Refund
from support_agent.store.errors import ActionNotAllowed, OrderNotFound

_CANCELLABLE = {"pending", "paid", "processing"}
_ADDRESS_CHANGEABLE = {"pending", "paid", "processing"}
_REFUNDABLE = {"paid", "processing", "shipped", "delivered"}
_COUNTED_REFUND_STATUSES = ("pending", "approved", "processed")


def _locked_order(session: Session, order_number: str) -> Order:
    order = session.scalars(
        select(Order).where(Order.order_number == order_number).with_for_update()
    ).one_or_none()
    if order is None:
        raise OrderNotFound(order_number)
    return order


def cancel_order(session: Session, order_number: str) -> None:
    order = _locked_order(session, order_number)
    if order.status not in _CANCELLABLE:
        raise ActionNotAllowed(f"order cannot be cancelled in status '{order.status}'")
    order.status = "cancelled"
    session.flush()


def issue_refund(session: Session, order_number: str, amount_cents: int, reason: str) -> None:
    if amount_cents <= 0:
        raise ActionNotAllowed("refund amount must be positive")
    order = _locked_order(session, order_number)
    if order.status not in _REFUNDABLE:
        raise ActionNotAllowed(f"order cannot be refunded in status '{order.status}'")
    already = session.scalar(
        select(func.coalesce(func.sum(Refund.amount_cents), 0)).where(
            Refund.order_id == order.id, Refund.status.in_(_COUNTED_REFUND_STATUSES)
        )
    )
    if (already or 0) + amount_cents > order.total_cents:
        raise ActionNotAllowed("refund would exceed the order total")
    session.add(
        Refund(order_id=order.id, amount_cents=amount_cents, status="processed", reason=reason)
    )
    if (already or 0) + amount_cents == order.total_cents:
        order.status = "refunded"
    session.flush()


def change_shipping_address(
    session: Session,
    order_number: str,
    line1: str,
    city: str,
    postal_code: str,
    country: str,
    line2: str | None = None,
    region: str | None = None,
) -> None:
    order = _locked_order(session, order_number)
    if order.status not in _ADDRESS_CHANGEABLE:
        raise ActionNotAllowed(f"address cannot change in status '{order.status}'")
    address = Address(
        customer_id=order.customer_id,
        line1=line1,
        line2=line2,
        city=city,
        region=region,
        postal_code=postal_code,
        country=country,
    )
    session.add(address)
    session.flush()
    order.shipping_address_id = address.id
    session.flush()
