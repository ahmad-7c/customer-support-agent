"""The web channel: `POST /chat` (Server-Sent Events) and `GET /chat/history` (M7).

Rules this file enforces (agent-safety 3, 4, 8):
- The browser sends an opaque random `client_id` (192 bits from the widget); it is the only
  identity, so it is a bearer secret. It travels in the JSON body or the `X-Client-Id` header,
  never in a URL (URLs end up in access logs and proxies). It is hashed by
  `ConversationService`, and nothing here logs it, a message or a reply.
- One `message` event carries the whole reply, sent only after the agent and its guardrails
  finished. Partial model tokens are never streamed, so an unchecked sentence cannot leak.
- Any failure becomes a fixed apology: no traceback, class name or path reaches the browser.
- Limits are per client id and per IP. `X-Forwarded-For` is ignored (anyone can forge it);
  behind a trusted proxy, run uvicorn with `--proxy-headers` so `request.client` is correct.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from support_agent.api.wiring import get_conversation_service
from support_agent.channels.ratelimit import client_key
from support_agent.conversations.service import ConversationService

logger = logging.getLogger(__name__)

CLIENT_ID_PATTERN = r"^[A-Za-z0-9_-]{22,64}$"
MAX_MESSAGE_CHARS = 4000
KEEPALIVE_SECONDS = 15.0
HISTORY_LIMIT = 100
HISTORY_POLL_FACTOR = 6  # the widget polls every 5 s (12 a minute): allow headroom
APOLOGY = (
    "Sorry, something went wrong on our side. Please try again in a moment, "
    "or ask me to connect you with a human agent."
)

ClientId = Annotated[str, Field(pattern=CLIENT_ID_PATTERN)]
router = APIRouter(tags=["chat"])
_background: set[asyncio.Task[str]] = set()


class ChatIn(BaseModel):
    client_id: ClientId
    message: Annotated[str, Field(min_length=1, max_length=MAX_MESSAGE_CHARS)]

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message is blank")
        return value


def _on_turn_done(task: "asyncio.Task[str]") -> None:
    _background.discard(task)
    if task.cancelled():
        return
    exc = task.exception()  # retrieved, so asyncio never logs its text (it may contain PII)
    if exc is not None:
        logger.error("web chat turn failed: %s", type(exc).__name__)


def track_turn(turn: Coroutine[Any, Any, str]) -> "asyncio.Task[str]":
    """Run a turn as a task that finishes (and is saved) even if the browser disconnects."""
    task = asyncio.create_task(turn)
    _background.add(task)
    task.add_done_callback(_on_turn_done)
    return task


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _client_ip(request: Request) -> str:
    return client_key(request.client.host if request.client else None)


def _limited(request: Request, bucket: str, client_id: str) -> Response | None:
    limiter = request.app.state.web_limiters[bucket]
    wait: int = limiter.hit([f"c:{client_id}", f"ip:{_client_ip(request)}"])
    if wait:
        return JSONResponse(
            {"detail": "Too many messages. Please wait a moment."},
            status_code=429,
            headers={"Retry-After": str(wait)},
        )
    return None


@router.post("/chat")
async def chat(
    body: ChatIn,
    request: Request,
    service: Annotated[ConversationService, Depends(get_conversation_service)],
) -> Response:
    blocked = _limited(request, "chat", body.client_id)
    if blocked is not None:
        return blocked
    task = track_turn(service.handle_message("web", body.client_id, body.message))

    async def events() -> AsyncIterator[str]:
        yield _sse("status", {"state": "thinking"})
        while not task.done():
            await asyncio.wait({task}, timeout=KEEPALIVE_SECONDS)
            if not task.done():
                yield ": keep-alive\n\n"
        reply = APOLOGY if task.exception() is not None else task.result()
        yield _sse("message", {"text": reply})
        yield _sse("done", {})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/chat/history")
async def history(
    request: Request,
    client_id: Annotated[str, Header(alias="X-Client-Id", pattern=CLIENT_ID_PATTERN)],
    service: Annotated[ConversationService, Depends(get_conversation_service)],
) -> Response:
    blocked = _limited(request, "history", client_id)
    if blocked is not None:
        return blocked
    rows = await asyncio.to_thread(service.history, "web", client_id, HISTORY_LIMIT)
    payload = {"messages": [{"role": r, "text": t, "at": at.isoformat()} for r, t, at in rows]}
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})
