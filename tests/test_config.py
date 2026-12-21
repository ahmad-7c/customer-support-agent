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


def _admin_settings(token: str) -> Any:
    from pydantic import SecretStr

    from support_agent.config import Settings

    return Settings(database_url=SecretStr(URL), admin_api_token=SecretStr(token), _env_file=None)


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_admin_token_means_disabled(blank: str) -> None:
    """`ADMIN_API_TOKEN=` copied from .env.example must not let an empty header in."""
    assert _admin_settings(blank).admin_api_token is None


def test_short_admin_token_is_rejected() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as exc:
        _admin_settings("short-token")
    assert "short-token" not in str(exc.value)


def test_api_docs_are_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from support_agent.config import ApiSettings

    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    assert ApiSettings(_env_file=None).api_docs_enabled is False


def test_blank_provider_keys_mean_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from support_agent.config import Settings

    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("GEMINI_API_KEY", "  ")
    monkeypatch.setenv("COHERE_API_KEY", "")
    s = Settings(_env_file=None)
    assert s.gemini_api_key is None and s.cohere_api_key is None
    assert s.embedding_model == "gemini-embedding-001"
    assert 0.0 < s.kb_min_score < 1.0


def test_gemini_key_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    from support_agent.config import Settings

    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-secret-value-123")
    s = Settings(_env_file=None)
    assert (
        "gem-secret-value-123" not in repr(s) and "gem-secret-value-123" not in s.model_dump_json()
    )


def test_settings_errors_never_echo_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """A config error must not print values (pydantic shows inputs by default)."""
    from pydantic import ValidationError

    from support_agent.config import Settings

    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError) as info:
        Settings(_env_file=None, wasender_api_key="leaky-secret-value-123")
    assert "leaky-secret-value-123" not in str(info.value)


def test_tests_never_read_the_real_env_file() -> None:
    from support_agent.config import ApiSettings, Settings

    assert ApiSettings.model_config.get("env_file") is None
    assert Settings.model_config.get("env_file") is None
