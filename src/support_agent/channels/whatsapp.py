"""The WhatsApp channel through WaSenderAPI: `POST /webhooks/whatsapp` (M8, agent-safety rule 7).

Order of checks, each failing closed:
1. No webhook secret configured, or one shorter than 16 characters -> 503 (the endpoint is
   off, never open).
2. `X-Webhook-Signature` must equal the secret (`hmac.compare_digest`) -> else 401. This runs
   before the body is read or parsed, so an unauthenticated caller can make us do nothing.
3. Body over 64 KB -> 413. Malformed (or absurdly nested) JSON -> 400.
4. Only `messages-personal.received` is handled. Own messages (`fromMe`), groups, broadcasts,
   channels (newsletters), a chat id whose number is not the sender's, blank text, unusable
   phone numbers, stale or future-dated events (older than `WHATSAPP_MAX_EVENT_AGE_SECONDS`,
   more than a minute ahead) and senders over the rate limit are acknowledged and ignored.
5. The message id is recorded with `INSERT ... ON CONFLICT DO NOTHING`; a replay is ignored.
Then the answer is `200 {"status": "accepted"}` at once and the agent runs after the response
is sent (WaSender retries on slow answers). Phone numbers, texts and keys are never logged. The
raw phone is stored only in `whatsapp_contacts`, to route a human agent's reply; the agent and the
conversation tables only ever see its keyed hash.
"""

import asyncio
import hmac
import json
import logging
import math
import re
import time
import uuid
from collections.abc import Callable
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from support_agent.api.wiring import build_wa_sender, get_conversation_service
from support_agent.channels.web import APOLOGY
from support_agent.config import Settings, get_settings
from support_agent.conversations.service import ConversationService
from support_agent.db.models import Conversation, WhatsAppContact, WhatsAppEvent
from support_agent.db.session import make_engine, make_session_factory

logger = logging.getLogger(__name__)

EVENT = "messages-personal.received"
MAX_BODY_BYTES = 64 * 1024
WEBHOOK_PATH = "/webhooks/whatsapp"
MAX_MESSAGE_ID_CHARS = 200
MIN_PHONE_DIGITS = 7
MAX_PHONE_DIGITS = 15
MILLISECOND_TIMESTAMP_FLOOR = 100_000_000_000
MAX_CLOCK_SKEW_SECONDS = 60
MIN_WEBHOOK_SECRET_LENGTH = 16
# Chat ids that are never a one-to-one customer chat: groups, broadcast lists / status, channels.
NON_PERSONAL_JID_SUFFIXES = ("@g.us", "@broadcast", "@newsletter")
PHONE_JID_SUFFIXES = ("@s.whatsapp.net", "@c.us")

router = APIRouter(tags=["whatsapp"])


class Sender(Protocol):
    async def send(self, to: str, text: str) -> None: ...

    def enqueue(self, to: str, text: str) -> None: ...


class Message:
    """What we keep from a webhook event: nothing else is read."""

    __slots__ = ("message_id", "phone", "text")

    def __init__(self, message_id: str, phone: str, text: str) -> None:
        self.message_id = message_id
        self.phone = phone
        self.text = text


def get_wa_session_factory(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Callable[[], Session]:
    factory: sessionmaker[Session] | None = getattr(request.app.state, "wa_session_factory", None)
    if factory is None:
        factory = make_session_factory(make_engine(settings.database_url.get_secret_value()))
        request.app.state.wa_session_factory = factory
    return factory


async def get_wa_sender(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Sender:
    """Per-app send queue, built on first use. Async so it can remember the server's loop."""
    sender: Any = getattr(request.app.state, "wa_sender", None)
    if sender is None:
        if settings.wasender_api_key is None:
            logger.error("WhatsApp replies are off: WASENDER_API_KEY is not set")
            raise HTTPException(status_code=503, detail="WhatsApp is not available")
        sender = build_wa_sender(settings)
        request.app.state.wa_sender = sender
    return sender  # type: ignore[no-any-return]


def verify_signature(
    settings: Annotated[Settings, Depends(get_settings)],
    x_webhook_signature: Annotated[str | None, Header()] = None,
) -> None:
    if settings.wasender_webhook_secret is None:
        logger.error("WhatsApp webhook is off: WASENDER_WEBHOOK_SECRET is not set")
        raise HTTPException(status_code=503, detail="WhatsApp is not available")
    expected = settings.wasender_webhook_secret.get_secret_value().encode()
    if len(expected) < MIN_WEBHOOK_SECRET_LENGTH:
        logger.error(
            "WhatsApp webhook is off: WASENDER_WEBHOOK_SECRET must be at least %d characters",
            MIN_WEBHOOK_SECRET_LENGTH,
        )
        raise HTTPException(status_code=503, detail="WhatsApp is not available")
    given = (x_webhook_signature or "").encode()
    if not hmac.compare_digest(given, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")


async def _read_capped(request: Request) -> bytes | None:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            return None
    return bytes(body)


def canonical_phone(value: object) -> str | None:
    """Digits only, 7 to 15 of them (E.164 without the plus); None if unusable."""
    if not isinstance(value, str):
        return None
    digits = re.sub(r"[^0-9]", "", value)
    return digits if MIN_PHONE_DIGITS <= len(digits) <= MAX_PHONE_DIGITS else None


def _fresh(timestamp: object, max_age: int) -> bool:
    if isinstance(timestamp, bool) or not isinstance(timestamp, int | float):
        return False
    if not math.isfinite(timestamp):
        return False
    seconds = timestamp / 1000 if timestamp >= MILLISECOND_TIMESTAMP_FLOOR else timestamp
    age = time.time() - seconds
    return -MAX_CLOCK_SKEW_SECONDS <= age <= max_age


def _personal_chat_with(jid: object, phone: str) -> bool:
    """True if `remoteJid` is a one-to-one chat that can belong to `phone`.

    Groups, broadcasts and channels are refused. A phone-number chat id must carry the same
    number as the sender, so a reply can never be routed to someone other than who wrote.
    Linked ids (`@lid`) carry no number and are accepted on the sender number.
    """
    if not isinstance(jid, str) or "@" not in jid or jid.endswith(NON_PERSONAL_JID_SUFFIXES):
        return False
    if jid.endswith(PHONE_JID_SUFFIXES):
        return canonical_phone(jid.split("@", 1)[0].split(":", 1)[0]) == phone
    return True


def parse_event(payload: object, max_age: int) -> Message | None:
    """The message to answer, or None for anything we must ignore."""
    if not isinstance(payload, dict) or payload.get("event") != EVENT:
        return None
    if not _fresh(payload.get("timestamp"), max_age):
        return None
    data = payload.get("data")
    message = data.get("messages") if isinstance(data, dict) else None
    key = message.get("key") if isinstance(message, dict) else None
    if not isinstance(message, dict) or not isinstance(key, dict):
        return None
    if key.get("fromMe") is not False:
        return None
    message_id, text = key.get("id"), message.get("messageBody")
    phone = canonical_phone(key.get("cleanedSenderPn"))
    if phone is None or not _personal_chat_with(key.get("remoteJid"), phone):
        return None
    if not isinstance(message_id, str) or not 0 < len(message_id) <= MAX_MESSAGE_ID_CHARS:
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    return Message(message_id, phone, text)


def _first_time(factory: Callable[[], Session], message_id: str) -> bool:
    with factory() as db:
        result = db.execute(
            insert(WhatsAppEvent)
            .values(message_id=message_id)
            .on_conflict_do_nothing(index_elements=["message_id"])
            .returning(WhatsAppEvent.message_id)
        )
        inserted = result.scalar_one_or_none() is not None
        db.commit()
        return inserted


def _remember_contact(factory: Callable[[], Session], user_key: str, phone: str) -> None:
    with factory() as db:
        db.execute(
            insert(WhatsAppContact)
            .values(user_key=user_key, phone_e164=f"+{phone}")
            .on_conflict_do_nothing(index_elements=["user_key"])
        )
        db.commit()


async def _answer(
    service: ConversationService,
    factory: Callable[[], Session],
    sender: Sender,
    message: Message,
) -> None:
    to = f"+{message.phone}"
    try:
        user_key = service.user_key(message.phone)
        _remember_contact(factory, user_key, message.phone)
        reply = await service.handle_message("whatsapp", message.phone, message.text)
    except Exception as exc:
        logger.error("whatsapp turn failed: %s", type(exc).__name__)
        reply = APOLOGY
    try:
        await sender.send(to, reply)
    except Exception as exc:
        logger.error("whatsapp reply not sent: %s", type(exc).__name__)


@router.post(WEBHOOK_PATH, dependencies=[Depends(verify_signature)])
async def whatsapp_webhook(
    request: Request,
    background: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_settings)],
    service: Annotated[ConversationService, Depends(get_conversation_service)],
    sender: Annotated[Sender, Depends(get_wa_sender)],
    factory: Annotated[Callable[[], Session], Depends(get_wa_session_factory)],
) -> JSONResponse:
    ignored = JSONResponse({"status": "ignored"})
    raw = await _read_capped(request)
    if raw is None:
        raise HTTPException(status_code=413, detail="Payload too large")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="Invalid JSON") from None
    message = parse_event(payload, settings.whatsapp_max_event_age_seconds)
    if message is None:
        return ignored
    limiter = request.app.state.web_limiters["whatsapp"]
    if limiter.hit([f"wa:{message.phone}"]):
        logger.info("whatsapp sender over the rate limit, message dropped")
        return ignored
    if not await asyncio.to_thread(_first_time, factory, message.message_id):
        return ignored
    background.add_task(_answer, service, factory, sender, message)
    return JSONResponse({"status": "accepted"})


class WhatsAppNotifier:
    """Delivers a human agent's reply to the customer's phone (a `Notifier` for `HumanDesk`)."""

    def __init__(self, session_factory: Callable[[], Session], sender: Sender) -> None:
        self._factory = session_factory
        self._sender = sender

    def human_reply(self, channel: str, conversation_id: uuid.UUID, text: str) -> None:
        if channel != "whatsapp":
            return
        with self._factory() as db:
            phone = db.execute(
                select(WhatsAppContact.phone_e164)
                .join(Conversation, Conversation.user_key == WhatsAppContact.user_key)
                .where(Conversation.id == conversation_id)
            ).scalar_one_or_none()
        if phone is None:
            logger.warning(
                "conversation %s: no stored WhatsApp number, reply not sent", conversation_id
            )
            return
        self._sender.enqueue(phone, text)
