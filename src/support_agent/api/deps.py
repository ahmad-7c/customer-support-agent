"""FastAPI dependencies: database session, admin-token auth, human-reply notifier."""

import hmac
import logging
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session, sessionmaker

from support_agent.channels.ratelimit import SlidingWindowLimiter, client_key
from support_agent.config import Settings, get_settings
from support_agent.conversations.notifier import NoopNotifier, Notifier
from support_agent.db.session import make_session_factory

logger = logging.getLogger(__name__)


@lru_cache
def _factory() -> sessionmaker[Session]:
    return make_session_factory()


def get_db_session() -> Iterator[Session]:
    with _factory()() as session:
        yield session


def _admin_failures(request: Request, settings: Settings) -> SlidingWindowLimiter:
    """Wrong-token counter per client IP; lives on the app, so apps never share counters."""
    limiter: SlidingWindowLimiter | None = getattr(request.app.state, "admin_failures", None)
    if limiter is None:
        limiter = SlidingWindowLimiter(
            settings.admin_max_failures, window=settings.admin_lockout_seconds
        )
        request.app.state.admin_failures = limiter
    return limiter


def require_admin(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    x_admin_token: Annotated[str | None, Header()] = None,
) -> None:
    """Constant-time check of the `X-Admin-Token` header; 503 if the server has no token set.

    Brute-force guard: after `ADMIN_MAX_FAILURES` wrong tokens from one IP within
    `ADMIN_LOCKOUT_SECONDS`, that IP gets 429 + `Retry-After`, even with the right token, until
    the window passes. Correct tokens never count. A missing header is not a guess, so it does
    not count either.
    """
    if settings.admin_api_token is None:
        raise HTTPException(status_code=503, detail="Admin API is disabled: no token configured")
    failures = _admin_failures(request, settings)
    ip = client_key(request.client.host if request.client else None)
    wait = failures.retry_after([ip])
    if wait:
        logger.warning("admin API locked for a client after repeated wrong tokens")
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts; try again later",
            headers={"Retry-After": str(wait)},
        )
    expected = settings.admin_api_token.get_secret_value().encode()
    if x_admin_token is None:
        raise HTTPException(status_code=401, detail="Invalid or missing admin token")
    if not hmac.compare_digest(x_admin_token.encode(), expected):
        failures.hit([ip])
        raise HTTPException(status_code=401, detail="Invalid or missing admin token")


_NOOP_NOTIFIER = NoopNotifier()


async def get_notifier(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Notifier:
    """Delivers human replies to the customer's channel.

    Web customers poll the transcript, so only WhatsApp needs pushing: with a WaSender key set,
    replies on WhatsApp conversations are queued to the customer's phone (other channels are
    left to `WhatsAppNotifier` to skip). Without a key nothing is delivered.
    """
    if settings.wasender_api_key is None:
        return _NOOP_NOTIFIER
    from support_agent.channels.whatsapp import (
        WhatsAppNotifier,
        get_wa_sender,
        get_wa_session_factory,
    )

    sender = await get_wa_sender(request, settings)
    return WhatsAppNotifier(get_wa_session_factory(request, settings), sender)
