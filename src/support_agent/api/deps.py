"""FastAPI dependencies: database session and admin-token auth."""

import hmac
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session, sessionmaker

from support_agent.config import Settings, get_settings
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
