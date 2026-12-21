import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _never_read_real_env_file() -> None:
    """Tests must never load the owner's real `.env` (it holds live API keys)."""
    from support_agent.config import ApiSettings, Settings

    for cls in (ApiSettings, Settings):
        cls.model_config["env_file"] = None


_never_read_real_env_file()


def guarded_database_url() -> str:
    """DATABASE_URL, but only if it points at a throw-away database whose name ends in `_test`.

    The migration tests downgrade to base (drop every table), so they must never run against a
    development or production database. The URL itself is never printed (it holds a password).
    """
    from sqlalchemy.engine import make_url

    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.fail(
            "DATABASE_URL is not set. Integration tests need a real Postgres: "
            "run `docker compose up -d db` and export DATABASE_URL.",
            pytrace=False,
        )
    if not (make_url(url).database or "").endswith("_test"):
        pytest.fail(
            "Refusing to run integration tests: the database name in DATABASE_URL must end in "
            "'_test' (these tests drop and recreate every table).",
            pytrace=False,
        )
    return url


def alembic_config() -> Any:
    """Alembic config pinned to the guarded test database (never falls back to `.env`)."""
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    # configparser treats `%` as interpolation, so escape it (passwords may contain `%`)
    cfg.set_main_option("sqlalchemy.url", guarded_database_url().replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def database_url() -> str:
    return guarded_database_url()


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Any]:
    from alembic import command

    from support_agent.db.session import make_engine

    command.upgrade(alembic_config(), "head")
    eng = make_engine(database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Any) -> Iterator[Any]:
    """A session inside an outer transaction that is always rolled back."""
    from sqlalchemy.orm import Session

    connection = engine.connect()
    outer = connection.begin()
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()
        outer.rollback()
        connection.close()
