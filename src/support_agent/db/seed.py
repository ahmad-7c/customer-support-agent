"""Deterministic, idempotent fake data. Run: `python -m support_agent.db.seed`.

Everything is drawn from a fixed-seed generator in a fixed order, so the same rows are produced
on every run; rows that already exist (matched by email, sku, order number, tracking number)
are skipped, so running it twice changes nothing.
"""

import logging
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from faker import Faker
from sqlalchemy import select
from sqlalchemy.orm import Session

from support_agent.db.models import (
    Address,
    Customer,
    Inventory,
    Order,
    OrderItem,
    Product,
    Refund,
    Return,
    Shipment,
)

logger = logging.getLogger(__name__)

SEED = 20260101
BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)
CUSTOMER_COUNT = 25
PRODUCT_COUNT = 18
ORDER_COUNT = 48
CARRIERS = ("UPS", "FedEx", "DHL")
PRODUCT_WORDS = ("Backpack", "Sneakers", "Jacket", "Mug", "Lamp", "Headphones", "Watch", "Scarf")


@dataclass
class SeedReport:
    """How many rows were newly created, per table."""

    created: dict[str, int] = field(default_factory=dict)

    def add(self, table: str) -> None:
        self.created[table] = self.created.get(table, 0) + 1


def seed(session: Session) -> SeedReport:
    fake = Faker("en_US")
    fake.seed_instance(SEED)
    rng = random.Random(SEED)  # noqa: S311  (fake data, not security)
    report = SeedReport()

    products = _seed_products(session, fake, rng, report)
    customers = _seed_customers(session, fake, report)
    _seed_orders(session, rng, report, customers, products)
    session.flush()
    logger.info("seed finished: %s", report.created)
    return report


def _seed_products(
    session: Session, fake: Faker, rng: random.Random, report: SeedReport
) -> list[Product]:
    products: list[Product] = []
    for n in range(1, PRODUCT_COUNT + 1):
        sku = f"SKU-{n:04d}"
        name = f"{fake.color_name()} {PRODUCT_WORDS[n % len(PRODUCT_WORDS)]}"
        price = rng.randrange(500, 20000, 50)
        on_hand = rng.randrange(0, 200)
        reserved = rng.randrange(0, on_hand + 1)
        product = session.scalar(select(Product).where(Product.sku == sku))
        if product is None:
            product = Product(sku=sku, name=name, price_cents=price, currency="USD", active=True)
            session.add(product)
            session.flush()
            session.add(
                Inventory(
                    product_id=product.id, quantity_on_hand=on_hand, quantity_reserved=reserved
                )
            )
            report.add("products")
        products.append(product)
    return products


def _seed_customers(
    session: Session, fake: Faker, report: SeedReport
) -> list[tuple[Customer, Address]]:
    result: list[tuple[Customer, Address]] = []
    for n in range(1, CUSTOMER_COUNT + 1):
        email = f"customer{n:03d}@example.com"
        name = fake.name()
        phone = f"+1555{n:07d}"
        address_values = {
            "line1": fake.street_address(),
            "city": fake.city(),
            "region": fake.state_abbr(),
            "postal_code": fake.postcode(),
            "country": "US",
        }
        customer = session.scalar(select(Customer).where(Customer.email == email))
        if customer is None:
            customer = Customer(email=email, phone=phone, full_name=name)
            session.add(customer)
            report.add("customers")
        address = session.scalar(select(Address).where(Address.customer_id == customer.id))
        if address is None:
            address = Address(customer=customer, **address_values)
            session.add(address)
            report.add("addresses")
        session.flush()
        result.append((customer, address))
    return result


def _seed_orders(
    session: Session,
    rng: random.Random,
    report: SeedReport,
    customers: list[tuple[Customer, Address]],
    products: list[Product],
) -> None:
    statuses = ("paid", "processing", "shipped", "delivered", "delivered", "cancelled")
    for n in range(1, ORDER_COUNT + 1):
        # draw everything first so the random stream is identical whether or not the row exists
        order_number = f"ORD-{100000 + n}"
        customer, address = customers[(n - 1) % len(customers)]
        status = rng.choice(statuses)
        chosen = rng.sample(products, rng.randint(1, 3))
        quantities = [rng.randint(1, 3) for _ in chosen]
        shipping = rng.choice((0, 499, 899))
        carrier = rng.choice(CARRIERS)
        placed_at = BASE_TIME + timedelta(days=n, hours=n)
        return_roll = rng.random()

        if session.scalar(select(Order.id).where(Order.order_number == order_number)):
            continue

        subtotal = sum(p.price_cents * q for p, q in zip(chosen, quantities, strict=True))
        order = Order(
            order_number=order_number,
            customer=customer,
            shipping_address=address,
            status=status,
            subtotal_cents=subtotal,
            shipping_cents=shipping,
            total_cents=subtotal + shipping,
            currency="USD",
            created_at=placed_at,
        )
        session.add(order)
        session.flush()
        report.add("orders")

        items = [
            OrderItem(
                order_id=order.id, product_id=p.id, quantity=q, unit_price_cents=p.price_cents
            )
            for p, q in zip(chosen, quantities, strict=True)
        ]
        session.add_all(items)
        session.flush()
        report.add("order_items")

        if status in ("shipped", "delivered"):
            tracking = f"TRK{n:08d}"
            if session.scalar(select(Shipment.id).where(Shipment.tracking_number == tracking)):
                continue
            delivered = status == "delivered"
            session.add(
                Shipment(
                    order_id=order.id,
                    carrier=carrier,
                    tracking_number=tracking,
                    status="delivered" if delivered else "in_transit",
                    shipped_at=placed_at + timedelta(days=1),
                    delivered_at=placed_at + timedelta(days=4) if delivered else None,
                    eta=None if delivered else placed_at + timedelta(days=5),
                )
            )
            report.add("shipments")
            if delivered and return_roll < 0.3:
                ret = Return(
                    order_item_id=items[0].id,
                    quantity=1,
                    reason="Did not fit",
                    status="requested",
                )
                session.add(ret)
                session.flush()
                report.add("returns")
                session.add(
                    Refund(
                        order_id=order.id,
                        return_id=ret.id,
                        amount_cents=items[0].unit_price_cents,
                        status="pending",
                        reason="Return requested",
                    )
                )
                report.add("refunds")
        elif status == "cancelled":
            session.add(
                Refund(
                    order_id=order.id,
                    amount_cents=order.total_cents,
                    status="processed",
                    reason="Order cancelled",
                )
            )
            report.add("refunds")


def main() -> None:
    from support_agent.db.session import make_session_factory

    logging.basicConfig(level=logging.INFO)
    with make_session_factory()() as session:
        seed(session)
        session.commit()


if __name__ == "__main__":
    main()
