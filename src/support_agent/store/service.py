"""Read-only store service: returns Pydantic `*Out` schemas, never ORM objects."""

import hmac
import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from support_agent.db.models import (
    Customer,
    Inventory,
    Order,
    OrderItem,
    Product,
    Refund,
    Return,
    Shipment,
)
from support_agent.store.errors import OrderNotFound, ProductNotFound
from support_agent.store.schemas import (
    OrderItemOut,
    OrderOut,
    ProductOut,
    ReturnOut,
    ShipmentOut,
)

logger = logging.getLogger(__name__)

ORDER_NUMBER_PATTERN = r"^ORD-[0-9]{6}$"
_ORDER_NUMBER = re.compile(ORDER_NUMBER_PATTERN)
_MIN_PHONE_DIGITS = 7
MAX_PAGE_SIZE = 100
# Refunds in these states count against what is still refundable on an order.
COUNTED_REFUND_STATUSES = ("pending", "approved", "processed")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _shipment_out(s: Shipment) -> ShipmentOut:
    return ShipmentOut(
        carrier=s.carrier,
        tracking_number=s.tracking_number,
        status=s.status,
        shipped_at=s.shipped_at,
        delivered_at=s.delivered_at,
        eta=s.eta,
    )


class StoreService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _order(self, order_number: str) -> Order:
        order = self._session.scalars(
            select(Order)
            .where(Order.order_number == order_number)
            .options(
                selectinload(Order.items).selectinload(OrderItem.product),
                selectinload(Order.shipments),
            )
        ).one_or_none()
        if order is None:
            raise OrderNotFound(order_number)
        return order

    def get_order(self, order_number: str) -> OrderOut:
        order = self._order(order_number)
        address = order.shipping_address
        return OrderOut(
            order_number=order.order_number,
            status=order.status,
            created_at=order.created_at,
            currency=order.currency,
            subtotal_cents=order.subtotal_cents,
            shipping_cents=order.shipping_cents,
            total_cents=order.total_cents,
            items=[
                OrderItemOut(
                    sku=i.product.sku,
                    name=i.product.name,
                    quantity=i.quantity,
                    unit_price_cents=i.unit_price_cents,
                )
                for i in order.items
            ],
            shipments=[_shipment_out(s) for s in order.shipments],
            ship_to_city=address.city,
            ship_to_country=address.country,
        )

    def refundable_cents(self, order_number: str) -> int:
        """Order total minus refunds already counted against it (never negative)."""
        order = self._session.scalars(
            select(Order).where(Order.order_number == order_number)
        ).one_or_none()
        if order is None:
            raise OrderNotFound(order_number)
        already = self._session.scalar(
            select(func.coalesce(func.sum(Refund.amount_cents), 0)).where(
                Refund.order_id == order.id, Refund.status.in_(COUNTED_REFUND_STATUSES)
            )
        )
        return max(0, order.total_cents - int(already or 0))

    def get_shipments(self, order_number: str) -> list[ShipmentOut]:
        return [_shipment_out(s) for s in self._order(order_number).shipments]

    def get_returns(self, order_number: str) -> list[ReturnOut]:
        order = self._order(order_number)
        rows = self._session.execute(
            select(Return, Product.sku)
            .join(OrderItem, Return.order_item_id == OrderItem.id)
            .join(Product, OrderItem.product_id == Product.id)
            .where(OrderItem.order_id == order.id)
            .order_by(Return.created_at)
        ).all()
        return [
            ReturnOut(sku=sku, quantity=r.quantity, reason=r.reason, status=r.status)
            for r, sku in rows
        ]

    def _product_out(self, product: Product, inventory: Inventory | None) -> ProductOut:
        in_stock = (
            inventory is not None and inventory.quantity_on_hand > inventory.quantity_reserved
        )
        return ProductOut(
            sku=product.sku,
            name=product.name,
            price_cents=product.price_cents,
            currency=product.currency,
            in_stock=in_stock,
        )

    def list_products(
        self, *, active_only: bool = True, limit: int = 50, offset: int = 0
    ) -> list[ProductOut]:
        limit = max(1, min(limit, MAX_PAGE_SIZE))
        stmt = (
            select(Product, Inventory)
            .outerjoin(Inventory, Inventory.product_id == Product.id)
            .order_by(Product.sku)
            .limit(limit)
            .offset(max(0, offset))
        )
        if active_only:
            stmt = stmt.where(Product.active.is_(True))
        return [self._product_out(p, inv) for p, inv in self._session.execute(stmt).all()]

    def get_product(self, sku: str) -> ProductOut:
        row = self._session.execute(
            select(Product, Inventory)
            .outerjoin(Inventory, Inventory.product_id == Product.id)
            .where(Product.sku == sku)
        ).one_or_none()
        if row is None:
            raise ProductNotFound(sku)
        return self._product_out(row[0], row[1])

    def verify_customer(
        self, order_number: str, email: str | None = None, phone: str | None = None
    ) -> bool:
        """True only if the email or phone matches the order's customer. Fails closed.

        Never raises and never says which part was wrong.
        """
        if not _ORDER_NUMBER.fullmatch(order_number or ""):
            return False
        # One query on every path, so an unknown order and a wrong email take about as long.
        row = self._session.execute(
            select(Customer.email, Customer.phone)
            .join(Order, Order.customer_id == Customer.id)
            .where(Order.order_number == order_number)
        ).one_or_none()
        stored_email, stored_phone = (row.email, row.phone) if row else ("", None)

        matched = False
        if email and email.strip():
            candidate = email.strip().lower().encode()
            matched |= hmac.compare_digest(candidate, stored_email.lower().encode())
        if phone and stored_phone:
            given, stored = _digits(phone), _digits(stored_phone)
            if len(given) >= _MIN_PHONE_DIGITS and len(stored) >= _MIN_PHONE_DIGITS:
                # the last 10 digits ignore country-code formatting differences
                matched |= hmac.compare_digest(given[-10:].encode(), stored[-10:].encode())
        matched = matched and row is not None
        if not matched:
            # same message whether the order exists or not; never log the credentials
            logger.info("verification failed for %s", order_number)
        return matched
