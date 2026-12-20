"""LLM providers and safe cross-provider fallback (agent-safety rule 9).

The Agents SDK has no fallback between providers, so `FallbackModel` implements the SDK's
`Model` interface itself: it asks each provider in order and moves on only when the failure is
the provider's fault (rate limit, 5xx, timeout, connection). A 4xx caused by our own request is
raised at once: another provider would get the same bad request. Every provider receives
exactly the same (already PII-masked) instructions, input and tools.
"""

import logging
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any

import openai
from agents import Model, ModelResponse, OpenAIChatCompletionsModel
from agents.items import TResponseInputItem, TResponseStreamEvent
from openai import AsyncOpenAI

from support_agent.config import Settings

if TYPE_CHECKING:
    from agents.agent_output import AgentOutputSchemaBase
    from agents.handoffs import Handoff
    from agents.model_settings import ModelSettings
    from agents.models.interface import ModelTracing
    from agents.tool import Tool
    from openai.types.responses.response_prompt_param import ResponsePromptParam

logger = logging.getLogger(__name__)

_SERVER_ERROR = 500


class AllProvidersFailed(Exception):  # noqa: N818 - name fixed by the public API
    """Every configured provider failed with a transient error."""


def is_transient(exc: BaseException) -> bool:
    """True for failures that another provider might not have."""
    if isinstance(exc, openai.APITimeoutError | openai.APIConnectionError):
        return True
    if isinstance(exc, openai.RateLimitError):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code >= _SERVER_ERROR
    return False


class FallbackModel(Model):
    """Try each `(name, model)` in order; fall back only on transient provider errors."""

    def __init__(self, models: Sequence[tuple[str, Model]]) -> None:
        if not models:
            raise ValueError("FallbackModel needs at least one model")
        self._models = list(models)
        self.last_provider: str | None = None  # who answered the latest request (logs, smoke test)

    @property
    def provider_names(self) -> list[str]:
        return [name for name, _ in self._models]

    async def get_response(
        self,
        system_instructions: str | None,
        input: str | list[TResponseInputItem],  # noqa: A002 - SDK signature
        model_settings: "ModelSettings",
        tools: "list[Tool]",
        output_schema: "AgentOutputSchemaBase | None",
        handoffs: "list[Handoff]",
        tracing: "ModelTracing",
        *,
        previous_response_id: str | None,
        conversation_id: str | None,
        prompt: "ResponsePromptParam | None",
    ) -> ModelResponse:
        errors: list[str] = []
        for name, model in self._models:
            try:
                response = await model.get_response(
                    system_instructions,
                    input,
                    model_settings,
                    tools,
                    output_schema,
                    handoffs,
                    tracing,
                    previous_response_id=previous_response_id,
                    conversation_id=conversation_id,
                    prompt=prompt,
                )
            except Exception as exc:
                if not is_transient(exc):
                    raise
                logger.warning(
                    "provider %s failed (%s); trying the next one", name, type(exc).__name__
                )
                errors.append(f"{name}: {type(exc).__name__}")
                continue
            self.last_provider = name
            logger.info("model response from provider %s", name)
            return response
        raise AllProvidersFailed("; ".join(errors))

    async def stream_response(  # async generator: an AsyncIterator, as the SDK expects
        self,
        system_instructions: str | None,
        input: str | list[TResponseInputItem],  # noqa: A002 - SDK signature
        model_settings: "ModelSettings",
        tools: "list[Tool]",
        output_schema: "AgentOutputSchemaBase | None",
        handoffs: "list[Handoff]",
        tracing: "ModelTracing",
        *,
        previous_response_id: str | None,
        conversation_id: str | None,
        prompt: "ResponsePromptParam | None",
    ) -> AsyncIterator[TResponseStreamEvent]:
        """Fall back only before the first event: after that the customer has seen text."""
        errors: list[str] = []
        for name, model in self._models:
            started = False
            try:
                stream = model.stream_response(
                    system_instructions,
                    input,
                    model_settings,
                    tools,
                    output_schema,
                    handoffs,
                    tracing,
                    previous_response_id=previous_response_id,
                    conversation_id=conversation_id,
                    prompt=prompt,
                )
                async for event in stream:
                    if not started:
                        started = True
                        self.last_provider = name
                        logger.info("model stream from provider %s", name)
                    yield event
            except Exception as exc:
                if started or not is_transient(exc):
                    raise
                logger.warning(
                    "provider %s failed (%s); trying the next one", name, type(exc).__name__
                )
                errors.append(f"{name}: {type(exc).__name__}")
                continue
            return
        raise AllProvidersFailed("; ".join(errors))

    async def close(self) -> None:
        for _, model in self._models:
            await model.close()


def _chat_model(model_id: str, api_key: str, base_url: str, settings: Settings) -> Model:
    """Chat Completions (not Responses): Gemini, Groq and Ollama only speak Chat Completions.

    The SDK's converter sends no `messages[].name` and no `n`, so Groq's limits are met.
    """
    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=settings.agent_request_timeout_seconds,
        max_retries=settings.agent_provider_max_retries,
    )
    return OpenAIChatCompletionsModel(model=model_id, openai_client=client)


def build_models(settings: Settings) -> list[tuple[str, Model]]:
    """The configured providers in fallback order; a provider without a key is skipped."""
    candidates: list[tuple[str, Any, str, str]] = [
        ("gemini", settings.gemini_api_key, settings.agent_primary_model, settings.gemini_base_url),
        ("groq", settings.groq_api_key, settings.agent_fallback_model, settings.groq_base_url),
        (
            "ollama",
            settings.ollama_api_key,
            settings.agent_last_resort_model,
            settings.ollama_base_url,
        ),
    ]
    return [
        (name, _chat_model(model_id, key.get_secret_value(), url, settings))
        for name, key, model_id, url in candidates
        if key is not None
    ]


def build_model(settings: Settings) -> FallbackModel:
    """Production model: every configured provider behind one `FallbackModel`."""
    models = build_models(settings)
    if not models:
        raise RuntimeError("no LLM provider configured: set GEMINI_API_KEY and/or GROQ_API_KEY")
    return FallbackModel(models)
