"""Application settings, read from environment variables / `.env`."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_ADMIN_TOKEN_LENGTH = 16


class ApiSettings(BaseSettings):
    """Settings the web app needs at import time; no secrets, so no database URL required."""

    # hide_input_in_errors: a config error must never echo a secret value from .env
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # /docs, /redoc and /openapi.json map every admin route, so they are opt-in.
    api_docs_enabled: bool = False

    # Web chat (M7). Origins allowed to call /chat from a browser (JSON list in .env); empty means
    # same-origin only. Never applies to /admin. Requests per minute per client id and per IP.
    cors_origins: list[str] = Field(default_factory=list)
    web_rate_limit_per_minute: int = Field(default=20, ge=1, le=600)

    # Hardening (M9). Any request body larger than this is refused with 413, chunked ones too.
    max_request_bytes: int = Field(default=1_000_000, ge=1, le=50_000_000)
    # Wrong admin tokens per client IP within the window before that IP is locked out (429).
    admin_max_failures: int = Field(default=10, ge=1, le=1000)
    admin_lockout_seconds: float = Field(default=300.0, gt=0, le=86_400)


class Settings(ApiSettings):
    """Secrets are `SecretStr`, so they never show up in repr, str or JSON dumps."""

    database_url: SecretStr
    admin_api_token: SecretStr | None = None

    # Knowledge base (M3). Optional providers are skipped when their key is blank.
    gemini_api_key: SecretStr | None = None
    cohere_api_key: SecretStr | None = None
    embedding_model: str = "gemini-embedding-001"
    rerank_model: str = "rerank-v3.5"
    # Confidence gate: cosine similarity (vector leg) the best hit must reach. Starting value
    # measured on DocuMind with gemini-embedding-001 (0.5594); re-measure on this store's
    # policies with `python -m support_agent.kb.eval --calibrate` once GEMINI_API_KEY is set.
    kb_min_score: float = Field(default=0.56, ge=0.0, le=1.0)
    kb_top_k: int = Field(default=4, ge=1, le=20)

    # Agent (M4). Tried in order: primary (Gemini), fallback (Groq), last resort (Ollama Cloud).
    # A provider whose key is blank is skipped. Model ids and URLs are config, never code.
    groq_api_key: SecretStr | None = None
    ollama_api_key: SecretStr | None = None
    agent_primary_model: str = "gemini-3.8-flash"
    agent_fallback_model: str = "llama-3.3-70b-versatile"
    agent_last_resort_model: str = "gpt-oss:120b"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    ollama_base_url: str = "https://ollama.com/v1"
    agent_request_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    # Retries inside one provider (openai client) before falling back to the next provider.
    agent_provider_max_retries: int = Field(default=1, ge=0, le=5)
    agent_max_turns: int = Field(default=6, ge=1, le=20)

    # Conversation memory (M5). The user key secret turns channel user ids (phone numbers) into
    # keyed hashes before they are stored; required as soon as a channel handles a message.
    user_key_secret: SecretStr | None = None
    # A conversation idle this long is closed and the next message starts a fresh one.
    conversation_idle_hours: float = Field(default=24.0, gt=0, le=24 * 30)
    # Most history items (messages, tool calls, tool results) replayed to the model per turn.
    conversation_max_items: int = Field(default=40, ge=2, le=200)

    # WhatsApp via WaSenderAPI (M8). The webhook secret is required to accept any webhook; the API
    # key is required to reply. Trial plans allow 1 message a minute: set the interval to 60.
    wasender_api_key: SecretStr | None = None
    wasender_webhook_secret: SecretStr | None = None
    wasender_base_url: str = "https://www.wasenderapi.com"
    whatsapp_min_send_interval_seconds: float = Field(default=5.0, ge=0, le=3600)
    # Webhook events older than this are dropped (replay protection).
    whatsapp_max_event_age_seconds: int = Field(default=300, ge=1, le=86_400)

    # Retention (M9), applied by `python -m support_agent.maintenance`. Closed conversations
    # (with their messages, PII vault and agent history) older than this are deleted; open,
    # escalated or awaiting-approval ones never are. Webhook dedupe ids are kept a few days only.
    retention_message_days: int = Field(default=180, ge=1, le=3650)
    retention_whatsapp_event_days: int = Field(default=7, ge=1, le=365)

    @field_validator(
        "gemini_api_key",
        "cohere_api_key",
        "groq_api_key",
        "ollama_api_key",
        "user_key_secret",
        "wasender_api_key",
        "wasender_webhook_secret",
    )
    @classmethod
    def _blank_key_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        """`GEMINI_API_KEY=` in `.env` means "not configured", not "an empty key"."""
        if value is None or not value.get_secret_value().strip():
            return None
        return value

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
