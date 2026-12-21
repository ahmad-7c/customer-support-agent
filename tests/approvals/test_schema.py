"""Migration 0005: approval_requests and escalations, their checks and the dedupe index."""

import uuid
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from tests.approvals.conftest import Shop
from tests.conftest import alembic_config

pytestmark = pytest.mark.integration


def test_tables_exist_and_migration_round_trips(engine: Any) -> None:
    from alembic import command
    from sqlalchemy import inspect

    cfg = alembic_config()
    assert {"approval_requests", "escalations"} <= set(inspect(engine).get_table_names())
    try:
        command.downgrade(cfg, "0004")
        assert not ({"approval_requests", "escalations"} & set(inspect(engine).get_table_names()))
    finally:
        command.upgrade(cfg, "head")
    assert {"approval_requests", "escalations"} <= set(inspect(engine).get_table_names())


def _insert(
    shop: Shop, conv: str, order: str, kind: str = "cancellation", status: str = "pending"
) -> None:
    shop.world.execute(
        "INSERT INTO approval_requests (id, conversation_id, order_id, kind, payload,"
        " customer_reason, status) VALUES (:id, :c, (SELECT id FROM orders WHERE"
        " order_number = :n), :k, '{}'::jsonb, 'r', :s)",
        id=str(uuid.uuid4()),
        c=conv,
        n=order,
        k=kind,
        s=status,
    )


def test_only_one_pending_request_per_order_and_kind(shop: Shop) -> None:
    order, conv = shop.order(), shop.conversation()
    _insert(shop, conv, order)
    with pytest.raises(IntegrityError):
        _insert(shop, conv, order)
    _insert(shop, conv, order, kind="refund")  # another kind is fine


def test_a_new_pending_request_is_allowed_once_the_old_one_is_decided(shop: Shop) -> None:
    order, conv = shop.order(), shop.conversation()
    _insert(shop, conv, order, status="rejected")
    _insert(shop, conv, order, status="pending")
    _insert(shop, conv, order, status="executed")
    assert shop.count("approval_requests") == 3


@pytest.mark.parametrize("kind", ["discount", ""])
def test_unknown_kind_rejected(shop: Shop, kind: str) -> None:
    with pytest.raises(IntegrityError):
        _insert(shop, shop.conversation(), shop.order(), kind=kind)


def test_unknown_status_rejected(shop: Shop) -> None:
    with pytest.raises(IntegrityError):
        _insert(shop, shop.conversation(), shop.order(), status="done")


def test_escalation_reason_and_status_are_checked(shop: Shop) -> None:
    conv = shop.conversation()
    sql = "INSERT INTO escalations (id, conversation_id, reason, status) VALUES (:i, :c, :r, :s)"
    shop.world.execute(sql, i=str(uuid.uuid4()), c=conv, r="legal_safety", s="open")
    for reason, status in (("because", "open"), ("legal_safety", "pending")):
        with pytest.raises(IntegrityError):
            shop.world.execute(sql, i=str(uuid.uuid4()), c=conv, r=reason, s=status)


def test_deleting_a_conversation_keeps_requests_as_audit_and_removes_escalations(
    shop: Shop,
) -> None:
    """Approval decisions are audit records (migration 0007): the link is cleared, not the row."""
    order, conv = shop.order(), shop.conversation()
    _insert(shop, conv, order, status="executed")
    shop.world.execute(
        "INSERT INTO escalations (id, conversation_id, reason, status)"
        " VALUES (:i, :c, 'customer_request', 'open')",
        i=str(uuid.uuid4()),
        c=conv,
    )
    shop.world.execute("DELETE FROM conversations WHERE id = :c", c=conv)
    assert shop.count("approval_requests") == 1
    assert shop.world.scalar("SELECT conversation_id FROM approval_requests") is None
    assert shop.count("escalations") == 0
