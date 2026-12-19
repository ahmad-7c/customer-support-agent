from typing import Any

import pytest

PASSWORD = "s3cret-pw-do-not-leak"  # noqa: S105
URL = f"postgresql+psycopg://support:{PASSWORD}@localhost:5432/support_agent"


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Any:
    from support_agent.config import Settings

    monkeypatch.setenv("DATABASE_URL", URL)
    return Settings()


def test_settings_reads_database_url_from_env(settings: Any) -> None:
    assert settings.database_url.get_secret_value() == URL


def test_repr_and_str_hide_the_password(settings: Any) -> None:
    assert PASSWORD not in repr(settings)
    assert PASSWORD not in str(settings)


def test_json_dump_hides_the_password(settings: Any) -> None:
    assert PASSWORD not in settings.model_dump_json()


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    from support_agent.config import get_settings

    monkeypatch.setenv("DATABASE_URL", URL)
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()
