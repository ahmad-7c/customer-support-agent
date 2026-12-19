"""Application settings, read from environment variables / `.env`."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Secrets are `SecretStr`, so they never show up in repr, str or JSON dumps."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()
