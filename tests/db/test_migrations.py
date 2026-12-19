from typing import Any

import pytest

from tests.db.conftest import alembic_config

pytestmark = pytest.mark.integration

TABLES = {
    "customers",
    "addresses",
    "products",
    "inventory",
    "orders",
    "order_items",
    "shipments",
    "returns",
    "refunds",
}


def _table_names(engine: Any) -> set[str]:
    from sqlalchemy import inspect

    return set(inspect(engine).get_table_names())


def test_upgrade_head_creates_all_tables(engine: Any) -> None:
    assert _table_names(engine) >= TABLES


def test_downgrade_base_then_upgrade_head_round_trips(engine: Any) -> None:
    from alembic import command

    cfg = alembic_config()
    try:
        command.downgrade(cfg, "base")
        assert not (TABLES & _table_names(engine))
    finally:
        command.upgrade(cfg, "head")
    assert _table_names(engine) >= TABLES
