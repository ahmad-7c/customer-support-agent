"""The composition root: builds the real `ConversationService` from settings, once per app.

Nothing here runs at import time. The first chat request builds the database engine, the
knowledge base (Gemini embeddings + optional Cohere rerank), the provider chain (Gemini, then
Groq, then Ollama) and the agent. Tests replace `get_conversation_service` with a fake-model
service through `app.dependency_overrides`, so no real AI API is ever called by them.
"""

import asyncio
import logging
import threading
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from support_agent.agent.providers import build_model
from support_agent.agent.service import AgentService
from support_agent.agent.support_agent import build_agent
from support_agent.channels.wasender import SendQueue, WaSenderClient
from support_agent.config import Settings, get_settings
from support_agent.conversations.service import (
    MIN_USER_KEY_SECRET_LENGTH,
    ConversationService,
)
from support_agent.db.session import make_engine, make_session_factory
from support_agent.kb.service import build_knowledge_base

logger = logging.getLogger(__name__)
_BUILD_LOCK = threading.Lock()


def missing_configuration(settings: Settings) -> list[str]:
    """Names of the settings the chat cannot run without (never their values)."""
    missing: list[str] = []
    if settings.user_key_secret is None or (
        len(settings.user_key_secret.get_secret_value()) < MIN_USER_KEY_SECRET_LENGTH
    ):
        missing.append(f"USER_KEY_SECRET (at least {MIN_USER_KEY_SECRET_LENGTH} characters)")
    if settings.gemini_api_key is None:
        missing.append("GEMINI_API_KEY (knowledge base embeddings)")
    if settings.gemini_api_key is None and settings.groq_api_key is None:
        missing.append("GEMINI_API_KEY or GROQ_API_KEY (the agent's model)")
    return missing


def build_conversation_service(settings: Settings) -> ConversationService:
    """Wire every layer together. Raises `RuntimeError` naming what is missing."""
    missing = missing_configuration(settings)
    if missing:
        raise RuntimeError("chat is not configured, set in .env: " + "; ".join(missing))
    factory = make_session_factory(make_engine(settings.database_url.get_secret_value()))
    kb = build_knowledge_base(settings, factory)
    agent = AgentService(build_agent(build_model(settings)), max_turns=settings.agent_max_turns)
    return ConversationService(
        factory,
        agent,
        kb,
        user_key_secret=settings.user_key_secret,
        idle_hours=settings.conversation_idle_hours,
        max_items=settings.conversation_max_items,
    )


def build_wa_sender(settings: Settings) -> SendQueue:
    """The real WaSender client behind a rate-limited queue; only called with a key set.

    Must run on the server's event loop (the queue remembers it for thread-side `enqueue`).
    """
    if settings.wasender_api_key is None:
        raise RuntimeError("WASENDER_API_KEY is not set")
    client = WaSenderClient(
        settings.wasender_api_key.get_secret_value(), settings.wasender_base_url
    )
    queue = SendQueue(client, min_interval_seconds=settings.whatsapp_min_send_interval_seconds)
    queue.attach(asyncio.get_running_loop())
    return queue


def get_conversation_service(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> ConversationService:
    """Per-app singleton. A missing key gives a safe 503 and a clear message in the server log."""
    service: ConversationService | None = getattr(request.app.state, "conversation_service", None)
    if service is not None:
        return service
    with _BUILD_LOCK:
        service = getattr(request.app.state, "conversation_service", None)
        if service is None:
            try:
                service = build_conversation_service(settings)
            except RuntimeError as exc:
                logger.error("%s", exc)
                raise HTTPException(status_code=503, detail="Chat is not available") from exc
            request.app.state.conversation_service = service
    return service
