"""FastAPI dependencies: database session, admin-token auth, human-reply notifier."""

import hmac
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session, sessionmaker

from support_agent.config import Settings, get_settings
from support_agent.conversations.notifier import NoopNotifier, Notifier
from support_agent.db.session import make_session_factory


@lru_cache
def _factory() -> sessionmaker[Session]:
    return make_session_factory()


def get_db_session() -> Iterator[Session]:
    with _factory()() as session:
        yield session


def require_admin(
    settings: Annotated[Settings, Depends(get_settings)],
    x_admin_token: Annotated[str | None, Header()] = None,
) -> None:
    """Constant-time check of the `X-Admin-Token` header; 503 if the server has no token set."""
    if settings.admin_api_token is None:
        raise HTTPException(status_code=503, detail="Admin API is disabled: no token configured")
    expected = settings.admin_api_token.get_secret_value().encode()
    if x_admin_token is None or not hmac.compare_digest(x_admin_token.encode(), expected):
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
