"""Application settings, read from environment variables / `.env`."""

from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_ADMIN_TOKEN_LENGTH = 16


class ApiSettings(BaseSettings):
    """Settings the web app needs at import time; no secrets, so no database URL required."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # /docs, /redoc and /openapi.json map every admin route, so they are opt-in.
    api_docs_enabled: bool = False


class Settings(ApiSettings):
    """Secrets are `SecretStr`, so they never show up in repr, str or JSON dumps."""

    database_url: SecretStr
    admin_api_token: SecretStr | None = None

    @field_validator("admin_api_token")
    @classmethod
    def _admin_token_strength(cls, value: SecretStr | None) -> SecretStr | None:
        """Blank means "admin API disabled"; a set token must be long enough to resist guessing.

        Without this, `ADMIN_API_TOKEN=` would accept a request with an empty header.
        """
        if value is None or not value.get_secret_value().strip():
            return None
        if len(value.get_secret_value()) < MIN_ADMIN_TOKEN_LENGTH:
            raise ValueError(
                f"ADMIN_API_TOKEN must be at least {MIN_ADMIN_TOKEN_LENGTH} characters"
            )
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
