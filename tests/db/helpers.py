"""Small builders for valid rows; production modules are imported lazily."""

import itertools
from typing import Any

_counter = itertools.count(1)


def make_customer(**overrides: Any) -> Any:
    from support_agent.db.models import Customer

    n = next(_counter)
    values: dict[str, Any] = {
        "email": f"buyer{n}@example.com",
        "phone": f"+1555000{n:04d}",
        "full_name": "Test Buyer",
    }
    values.update(overrides)
    return Customer(**values)


def make_address(customer: Any, **overrides: Any) -> Any:
    from support_agent.db.models import Address

    values: dict[str, Any] = {
        "customer": customer,
        "line1": "1 Test Street",
        "city": "Testville",
        "postal_code": "12345",
        "country": "US",
    }
    values.update(overrides)
    return Address(**values)


def make_product(**overrides: Any) -> Any:
    from support_agent.db.models import Product

    n = next(_counter)
    values: dict[str, Any] = {
        "sku": f"SKU-{n:05d}",
        "name": "Test Product",
        "price_cents": 2500,
        "currency": "USD",
        "active": True,
    }
    values.update(overrides)
    return Product(**values)


def make_order(customer: Any, address: Any, **overrides: Any) -> Any:
    from support_agent.db.models import Order

    n = next(_counter)
    values: dict[str, Any] = {
        "order_number": f"ORD-{n:06d}",
        "customer": customer,
        "shipping_address": address,
        "status": "paid",
        "subtotal_cents": 5000,
        "shipping_cents": 500,
        "total_cents": 5500,
        "currency": "USD",
    }
    values.update(overrides)
    return Order(**values)


def make_order_graph(session: Any) -> tuple[Any, Any, Any, Any]:
    """Persist customer, address, product and an order; return them."""
    customer = make_customer()
    address = make_address(customer)
    product = make_product()
    order = make_order(customer, address)
    session.add_all([customer, address, product, order])
    session.flush()
    return customer, address, product, order
