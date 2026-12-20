"""Provider list and safe fallback (agent-safety rule 9)."""

import asyncio
from typing import Any

import httpx2 as httpx
import openai
import pytest


def _response(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://x.test/v1"))


def _err(kind: str) -> Exception:
    if kind == "429":
        return openai.RateLimitError("slow down", response=_response(429), body=None)
    if kind == "500":
        return openai.InternalServerError("boom", response=_response(500), body=None)
    if kind == "503":
        return openai.APIStatusError("down", response=_response(503), body=None)
    if kind == "timeout":
        return openai.APITimeoutError(request=httpx.Request("POST", "https://x.test"))
    if kind == "connection":
        return openai.APIConnectionError(request=httpx.Request("POST", "https://x.test"))
    if kind == "400":
        return openai.BadRequestError("bad", response=_response(400), body=None)
    if kind == "401":
        return openai.AuthenticationError("nope", response=_response(401), body=None)
    raise AssertionError(kind)


class _Raises:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.inputs: list[Any] = []

    async def get_response(self, system_instructions: Any, input: Any, *a: Any, **k: Any) -> Any:  # noqa: A002
        self.inputs.append((system_instructions, input))
        raise self.exc


class _Works:
    def __init__(self) -> None:
        self.inputs: list[Any] = []

    async def get_response(self, system_instructions: Any, input: Any, *a: Any, **k: Any) -> Any:  # noqa: A002
        self.inputs.append((system_instructions, input))
        return "ok"


def _call(model: Any) -> Any:
    from agents import ModelSettings
    from agents.models.interface import ModelTracing

    return asyncio.run(
        model.get_response(
            "sys", "hello", ModelSettings(), [], None, [], ModelTracing.DISABLED,
            previous_response_id=None, conversation_id=None, prompt=None,
        )
    )  # fmt: skip


@pytest.mark.parametrize("kind", ["429", "500", "503", "timeout", "connection"])
def test_transient_errors_fall_back_to_next_provider(kind: str) -> None:
    from support_agent.agent.providers import FallbackModel

    bad, good = _Raises(_err(kind)), _Works()
    assert _call(FallbackModel([("gemini", bad), ("groq", good)])) == "ok"  # type: ignore[list-item]
    assert len(bad.inputs) == 1


@pytest.mark.parametrize("kind", ["400", "401"])
def test_client_errors_are_raised_without_fallback(kind: str) -> None:
    from support_agent.agent.providers import FallbackModel

    bad, good = _Raises(_err(kind)), _Works()
    with pytest.raises((openai.BadRequestError, openai.AuthenticationError)):
        _call(FallbackModel([("gemini", bad), ("groq", good)]))  # type: ignore[list-item]
    assert good.inputs == []


def test_all_providers_failing_raises_all_providers_failed() -> None:
    from support_agent.agent.providers import AllProvidersFailed, FallbackModel

    a, b = _Raises(_err("429")), _Raises(_err("500"))
    with pytest.raises(AllProvidersFailed):
        _call(FallbackModel([("gemini", a), ("groq", b)]))  # type: ignore[list-item]


def test_every_provider_gets_identical_input() -> None:
    from support_agent.agent.providers import FallbackModel

    a, b, c = _Raises(_err("429")), _Raises(_err("timeout")), _Works()
    _call(FallbackModel([("gemini", a), ("groq", b), ("ollama", c)]))  # type: ignore[list-item]
    assert a.inputs == b.inputs == c.inputs


def _settings(**keys: str) -> Any:
    from pydantic import SecretStr

    from support_agent.config import Settings

    return Settings(
        database_url=SecretStr("postgresql+psycopg://u:p@localhost/x_test"),
        _env_file=None,
        **{k: SecretStr(v) for k, v in keys.items()},  # type: ignore[arg-type]
    )


def test_build_models_skips_providers_without_a_key() -> None:
    from support_agent.agent.providers import build_models

    names = [n for n, _ in build_models(_settings(gemini_api_key="g", groq_api_key="q"))]
    assert names == ["gemini", "groq"]


def test_build_models_order_with_all_three_keys() -> None:
    from support_agent.agent.providers import build_models

    s = _settings(gemini_api_key="g", groq_api_key="q", ollama_api_key="o")
    assert [n for n, _ in build_models(s)] == ["gemini", "groq", "ollama"]


def test_build_models_with_no_keys_is_empty() -> None:
    from support_agent.agent.providers import build_models

    assert build_models(_settings()) == []


def test_settings_have_model_ids_in_config() -> None:
    s = _settings()
    assert s.agent_primary_model
    assert s.agent_fallback_model
    assert s.agent_last_resort_model
    assert s.groq_api_key is None
    assert s.ollama_api_key is None
