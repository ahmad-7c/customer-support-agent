from typing import Any

import pytest

pytestmark = pytest.mark.integration

MODEL_NAMES = [
    "Customer",
    "Address",
    "Product",
    "Inventory",
    "Order",
    "OrderItem",
    "Shipment",
    "Return",
    "Refund",
]


def _counts(session: Any) -> dict[str, int]:
    from sqlalchemy import func, select

    from support_agent.db import models

    return {
        n: session.scalar(select(func.count()).select_from(getattr(models, n))) for n in MODEL_NAMES
    }


def _fingerprint(session: Any) -> tuple[list[str], list[str]]:
    from sqlalchemy import select

    from support_agent.db.models import Customer, Order

    emails = sorted(session.scalars(select(Customer.email)))
    numbers = sorted(session.scalars(select(Order.order_number)))
    return emails, numbers


def test_seed_fills_every_table(session: Any) -> None:
    from support_agent.db.seed import seed

    seed(session)
    counts = _counts(session)
    assert all(v > 0 for v in counts.values()), counts
    assert counts["Customer"] >= 20
    assert counts["Product"] >= 15
    assert counts["Order"] >= 40


def test_seed_is_idempotent(session: Any) -> None:
    from support_agent.db.seed import seed

    seed(session)
    first = _counts(session)
    seed(session)
    assert _counts(session) == first


def test_seed_is_deterministic(session: Any) -> None:
    from support_agent.db.seed import seed

    savepoint = session.begin_nested()
    seed(session)
    first = _fingerprint(session)
    savepoint.rollback()

    seed(session)
    assert _fingerprint(session) == first


def test_seed_customers_are_fake(session: Any) -> None:
    from sqlalchemy import select

    from support_agent.db.models import Customer
    from support_agent.db.seed import seed

    seed(session)
    emails = list(session.scalars(select(Customer.email)))
    assert emails
    assert all(e.endswith("@example.com") for e in emails)


def test_seed_report_is_returned(session: Any) -> None:
    from support_agent.db.seed import seed

    assert seed(session) is not None
