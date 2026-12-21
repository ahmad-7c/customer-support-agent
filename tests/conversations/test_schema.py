"""Migration 0004 and the table constraints (channel / status / counters / user_key)."""

import uuid
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from tests.conftest import alembic_config
from tests.conversations.conftest import World

pytestmark = pytest.mark.integration

TABLES = {"conversations", "messages", "pii_vault_entries", "agent_session_items"}


def _tables(engine: Any) -> set[str]:
    from sqlalchemy import inspect

    return set(inspect(engine).get_table_names())


def test_upgrade_head_creates_conversation_tables(engine: Any) -> None:
    assert _tables(engine) >= TABLES


def test_migration_0004_downgrades_and_upgrades_again(engine: Any) -> None:
    from alembic import command

    cfg = alembic_config()
    try:
        command.downgrade(cfg, "0003")
        assert not (TABLES & _tables(engine))
    finally:
        command.upgrade(cfg, "head")
    assert _tables(engine) >= TABLES


def _insert(world: World, channel: str = "web", status: str = "open", failed: int = 0) -> None:
    world.execute(
        "INSERT INTO conversations (id, channel, user_key, status, failed_verifications) "
        "VALUES (:i, :c, :k, :s, :f)",
        i=uuid.uuid4(),
        c=channel,
        k="k",
        s=status,
        f=failed,
    )


@pytest.mark.parametrize(
    ("channel", "status", "failed"),
    [("sms", "open", 0), ("web", "pending", 0), ("web", "open", -1)],
)
def test_bad_values_are_rejected(world: World, channel: str, status: str, failed: int) -> None:
    with pytest.raises(IntegrityError):
        _insert(world, channel, status, failed)


def test_message_role_is_constrained(world: World) -> None:
    cid = uuid.uuid4()
    world.execute(
        "INSERT INTO conversations (id, channel, user_key, status) VALUES (:i, 'web', 'k', 'open')",
        i=cid,
    )
    with pytest.raises(IntegrityError):
        world.execute(
            "INSERT INTO messages (id, conversation_id, role, content) "
            "VALUES (:m, :c, 'system', 'x')",
            m=uuid.uuid4(),
            c=cid,
        )


def test_vault_placeholder_is_unique_per_conversation(world: World) -> None:
    cid = uuid.uuid4()
    world.execute(
        "INSERT INTO conversations (id, channel, user_key, status) VALUES (:i, 'web', 'k', 'open')",
        i=cid,
    )
    sql = (
        "INSERT INTO pii_vault_entries (conversation_id, placeholder, value) "
        "VALUES (:c, '[EMAIL_1]', 'a@b.co')"
    )
    world.execute(sql, c=cid)
    with pytest.raises(IntegrityError):
        world.execute(sql, c=cid)
