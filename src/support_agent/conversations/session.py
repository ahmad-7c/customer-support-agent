"""`PostgresAgentSession`: OpenAI Agents SDK memory stored in Postgres, masked text only.

The SDK's `Runner.run(..., session=...)` calls `get_items()` before a turn (the history the model
sees) and `add_items()` after it (the new user input, tool calls, tool results and the reply).
Everything here is already masked by `AgentService`; `redact` (the conversation's
`PIIVault.mask`) runs over every string again before it is written, so a value that slipped
through can never be stored or replayed (agent-safety rule 8).

The SDK is async and SQLAlchemy here is sync, so each database call runs in a worker thread.
"""

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any, cast

from agents import TResponseInputItem
from agents.memory import SessionSettings
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from support_agent.db.models.conversations import AgentSessionItem

DEFAULT_MAX_ITEMS = 40
# Structural fields the SDK matches on; masking them could only break the history.
_NOT_TEXT_KEYS = frozenset({"id", "call_id", "type", "role", "status", "name"})


def _redact(value: Any, redact: Callable[[str], str], key: str | None = None) -> Any:
    if isinstance(value, str):
        return value if key in _NOT_TEXT_KEYS else redact(value)
    if isinstance(value, dict):
        return {k: _redact(v, redact, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, redact) for v in value]
    return value


def _starts_at_user_turn(items: list[TResponseInputItem]) -> list[TResponseInputItem]:
    """Drop leading items until the first user message.

    A window cut in the middle of a turn can start with a tool result whose tool call was cut
    off; providers reject such a history (a "tool" message must follow its call).
    """
    for i, item in enumerate(items):
        if isinstance(item, dict) and item.get("role") == "user":
            return items[i:]
    return items


class PostgresAgentSession:
    """Implements the SDK `Session` protocol for one conversation.

    `get_items()` with no limit returns at most `max_items` (the newest), so a long chat cannot
    grow the prompt without bound. An explicit `limit` is honoured exactly, as the protocol says.
    """

    session_settings: SessionSettings | None = None

    def __init__(
        self,
        session_factory: Callable[[], Session],
        conversation_id: uuid.UUID,
        *,
        max_items: int = DEFAULT_MAX_ITEMS,
        redact: Callable[[str], str] | None = None,
    ) -> None:
        if max_items < 1:
            raise ValueError("max_items must be at least 1")
        self._factory = session_factory
        self._conversation_id = conversation_id
        self._max_items = max_items
        self._redact = redact
        self.session_id = str(conversation_id)

    # --- Session protocol ------------------------------------------------------------------

    async def get_items(self, limit: int | None = None) -> list[TResponseInputItem]:
        if limit is not None:
            return await asyncio.to_thread(self._latest, limit)
        return _starts_at_user_turn(await asyncio.to_thread(self._latest, self._max_items))

    async def add_items(self, items: list[TResponseInputItem]) -> None:
        if not items:
            return
        # JSON round trip: jsonb needs plain data; redact strings before they leave memory.
        plain = [json.loads(json.dumps(item, default=str)) for item in items]
        if self._redact is not None:
            plain = [_redact(item, self._redact) for item in plain]
        await asyncio.to_thread(self._insert, plain)

    async def pop_item(self) -> TResponseInputItem | None:
        return await asyncio.to_thread(self._pop)

    async def clear_session(self) -> None:
        await asyncio.to_thread(self._clear)

    # --- sync database work (runs in a worker thread) --------------------------------------

    def _latest(self, limit: int) -> list[TResponseInputItem]:
        if limit <= 0:
            return []
        with self._factory() as db:
            rows = db.scalars(
                select(AgentSessionItem.item)
                .where(AgentSessionItem.conversation_id == self._conversation_id)
                .order_by(AgentSessionItem.seq.desc())
                .limit(limit)
            ).all()
        return [cast(TResponseInputItem, item) for item in reversed(rows)]

    def _insert(self, items: list[dict[str, Any]]) -> None:
        with self._factory() as db:
            db.add_all(
                AgentSessionItem(conversation_id=self._conversation_id, item=item) for item in items
            )
            db.commit()

    def _pop(self) -> TResponseInputItem | None:
        with self._factory() as db:
            row = db.scalars(
                select(AgentSessionItem)
                .where(AgentSessionItem.conversation_id == self._conversation_id)
                .order_by(AgentSessionItem.seq.desc())
                .limit(1)
                .with_for_update()
            ).first()
            if row is None:
                return None
            item = row.item
            db.delete(row)
            db.commit()
        return cast(TResponseInputItem, item)

    def _clear(self) -> None:
        with self._factory() as db:
            db.execute(
                delete(AgentSessionItem).where(
                    AgentSessionItem.conversation_id == self._conversation_id
                )
            )
            db.commit()
