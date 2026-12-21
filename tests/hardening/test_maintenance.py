"""Retention: old data is purged, anything a human may still need is kept."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tests.approvals.conftest import Shop, shop, world  # noqa: F401

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _age_conversation(shop: Shop, conv: str, status: str, days: int) -> None:  # noqa: F811
    shop.world.execute(
        "UPDATE conversations SET status = :s, last_message_at = :t,"
        " closed_at = CASE WHEN CAST(:s AS varchar) = 'closed' THEN :t END WHERE id = :c",
        s=status,
        t=NOW - timedelta(days=days),
        c=conv,
    )


def _exists(shop: Shop, table: str, key: str, value: str) -> bool:  # noqa: F811
    sql = f"SELECT count(*) FROM {table} WHERE {key} = :v"  # noqa: S608
    return int(shop.world.scalar(sql, v=value)) == 1


def _purge(shop: Shop, **kwargs: int) -> None:  # noqa: F811
    from support_agent.maintenance import purge

    with shop.factory() as db:
        purge(db, NOW, **kwargs)
        db.commit()


def test_retention_defaults() -> None:
    from support_agent.config import Settings
    from tests.channels.conftest import make_settings

    settings: Settings = make_settings()
    assert settings.retention_message_days == 180


def test_old_whatsapp_events_are_deleted_recent_ones_kept(shop: Shop) -> None:  # noqa: F811
    old, fresh = uuid.uuid4().hex, uuid.uuid4().hex
    for mid, age in ((old, 10), (fresh, 1)):
        shop.world.execute(
            "INSERT INTO whatsapp_events (message_id, created_at) VALUES (:m, :t)",
            m=mid,
            t=NOW - timedelta(days=age),
        )
    try:
        _purge(shop)
        assert not _exists(shop, "whatsapp_events", "message_id", old)
        assert _exists(shop, "whatsapp_events", "message_id", fresh)
    finally:
        shop.world.execute(
            "DELETE FROM whatsapp_events WHERE message_id IN (:a, :b)", a=old, b=fresh
        )


def test_old_closed_conversation_is_deleted_with_its_messages(shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    shop.world.execute(
        "INSERT INTO messages (id, conversation_id, role, content) VALUES (:i, :c, 'customer', 'hi')",  # noqa: E501
        i=str(uuid.uuid4()),
        c=conv,
    )
    _age_conversation(shop, conv, "closed", 181)
    _purge(shop)
    assert not _exists(shop, "conversations", "id", conv)
    assert (
        shop.world.scalar("SELECT count(*) FROM messages WHERE conversation_id = :c", c=conv) == 0
    )


def test_recent_closed_conversation_is_kept(shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    _age_conversation(shop, conv, "closed", 30)
    _purge(shop)
    assert _exists(shop, "conversations", "id", conv)


@pytest.mark.parametrize("status", ["open", "escalated"])
def test_old_open_or_escalated_conversations_are_never_deleted(shop: Shop, status: str) -> None:  # noqa: F811
    conv = shop.conversation()
    _age_conversation(shop, conv, status, 400)
    _purge(shop)
    assert _exists(shop, "conversations", "id", conv)


def test_pending_approval_protects_its_conversation(shop: Shop) -> None:  # noqa: F811
    number = shop.order()
    conv = shop.conversation()
    request = shop.pending(conv, number, "refund")
    _age_conversation(shop, conv, "closed", 400)
    _purge(shop)
    assert _exists(shop, "conversations", "id", conv)
    assert _exists(shop, "approval_requests", "id", request)


@pytest.mark.parametrize("status", ["executed", "rejected", "failed"])
def test_decided_approval_survives_purge_as_audit_record(shop: Shop, status: str) -> None:  # noqa: F811
    """Who approved which refund is an audit record: the chat may go, the decision stays."""
    number = shop.order()
    conv = shop.conversation()
    request = shop.pending(conv, number, "refund")
    shop.world.execute(
        "UPDATE approval_requests SET status = :s, decided_by = 'staff', decided_at = now()"
        " WHERE id = :r",
        s=status,
        r=request,
    )
    _age_conversation(shop, conv, "closed", 400)
    _purge(shop)
    assert not _exists(shop, "conversations", "id", conv)
    assert _exists(shop, "approval_requests", "id", request)
    assert (
        shop.world.scalar("SELECT conversation_id FROM approval_requests WHERE id = :r", r=request)
        is None
    )


def test_custom_windows_are_respected(shop: Shop) -> None:  # noqa: F811
    conv = shop.conversation()
    _age_conversation(shop, conv, "closed", 10)
    _purge(shop, message_days=5)
    assert not _exists(shop, "conversations", "id", conv)


def test_module_is_runnable_as_a_cli() -> None:
    import support_agent.maintenance as m

    assert callable(m.main)
