"""`ConversationService.handle_message`: the one entry point every channel calls (M5).

One customer turn:
1. Find the customer's active conversation by `user_key` (a keyed hash of the channel user id),
   or start one. An `open` conversation idle longer than `idle_hours` is closed first.
2. Save the customer's raw message for staff (`messages`), before anything can fail.
3. Escalated conversation: a human owns it now, so reply with a fixed note and call no model.
4. Escalation trigger in the message (asks for a human, legal/safety topic, strong anger; see
   `support_agent.escalation`): escalate and answer with a fixed hand-off note, no model call.
5. Otherwise restore the PII vault, verified orders and failed-verification count, run the agent
   with a `PostgresAgentSession` (masked history only), then save the new state and the reply.

Turns of one customer are serialised in this process, so two quick messages cannot interleave
their vault or history writes.

A message longer than the agent accepts is answered with a fixed note before any of this: only a
capped copy is stored, and nothing reaches the model or its history (where it would be replayed
on every later turn). A turn that brings the failed verifications to the limit escalates the
conversation (repeated failure) and answers with the hand-off note. Failed verification attempts
of the last 24 hours follow the customer into a new conversation, so starting a fresh chat does
not reset the 3-attempt limit.
"""

import asyncio
import hashlib
import hmac
import logging
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from support_agent.agent.context import SupportContext
from support_agent.agent.guardrails import MAX_INPUT_CHARS
from support_agent.agent.pii import PLACEHOLDER, PIIVault
from support_agent.agent.service import TOO_LONG_REPLY, AgentService
from support_agent.agent.tools import MAX_VERIFICATION_ATTEMPTS
from support_agent.conversations.session import DEFAULT_MAX_ITEMS, PostgresAgentSession
from support_agent.db.models.conversations import (
    ACTIVE_STATUSES,
    CHANNELS,
    Conversation,
    Message,
    PIIVaultEntry,
)
from support_agent.escalation import detect_triggers, escalate
from support_agent.kb.service import KnowledgeBase

logger = logging.getLogger(__name__)

DEFAULT_IDLE_HOURS = 24.0
MIN_USER_KEY_SECRET_LENGTH = 16
# Failed verifications this recent still count when the customer starts a new conversation.
VERIFICATION_FAILURE_WINDOW = timedelta(hours=24)
TRUNCATED_MARK = " [truncated]"
ESCALATED_REPLY = (
    "Thanks for your message. A human agent from our team has this conversation now and "
    "will reply here as soon as they can."
)
HANDOFF_REPLY = (
    "I'm connecting you with a human agent from our team. They will reply here as soon as they can."
)


@dataclass(frozen=True)
class _Turn:
    """What a turn needs from the database, read in one short transaction."""

    conversation_id: uuid.UUID
    status: str
    vault_entries: dict[str, str]
    verified_orders: list[str]
    failed_verifications: int


def restore_vault(entries: dict[str, str]) -> PIIVault:
    """Rebuild a conversation's vault from its stored placeholder -> value pairs."""
    counters: dict[str, int] = {}
    for placeholder in entries:
        match = PLACEHOLDER.fullmatch(placeholder)
        if match:
            kind, n = match.group(1), int(match.group(2))
            counters[kind] = max(counters.get(kind, 0), n)
    vault = PIIVault.from_dict({"entries": entries, "counters": counters, "names": []})
    for placeholder, value in entries.items():
        if PIIVault.kind_of(placeholder) == "NAME":
            vault.register_name(value)  # re-arms masking of the name and its parts
    return vault


class ConversationService:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        agent: AgentService,
        kb: KnowledgeBase,
        *,
        user_key_secret: SecretStr | str | None,
        idle_hours: float = DEFAULT_IDLE_HOURS,
        max_items: int = DEFAULT_MAX_ITEMS,
    ) -> None:
        self._factory = session_factory
        self._agent = agent
        self._kb = kb
        secret = (
            user_key_secret.get_secret_value()
            if isinstance(user_key_secret, SecretStr)
            else user_key_secret
        )
        self._secret = (secret or "").strip()
        self._idle = timedelta(hours=idle_hours)
        self._max_items = max_items
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    def user_key(self, external_user_id: str) -> str:
        """HMAC-SHA256 of the channel user id: stable per customer, useless without the secret."""
        if len(self._secret) < MIN_USER_KEY_SECRET_LENGTH:
            raise RuntimeError(
                "user_key_secret is not configured (set USER_KEY_SECRET to a random value of at "
                f"least {MIN_USER_KEY_SECRET_LENGTH} characters)"
            )
        return hmac.new(
            self._secret.encode(), external_user_id.encode(), hashlib.sha256
        ).hexdigest()

    async def handle_message(self, channel: str, external_user_id: str, text: str) -> str:
        """Answer one customer message; returns the reply text for the channel to send."""
        if channel not in CHANNELS:
            raise ValueError(f"unknown channel: {channel!r}")
        if not external_user_id.strip():
            # Fail closed: blank ids would all share one conversation, vault and verified orders.
            raise ValueError("channel user id is blank")
        key = self.user_key(external_user_id)
        lock = self._locks.get(f"{channel}:{key}")
        if lock is None:
            lock = asyncio.Lock()
            self._locks[f"{channel}:{key}"] = lock
        async with lock:
            if len(text) > MAX_INPUT_CHARS:
                stored = text[:MAX_INPUT_CHARS] + TRUNCATED_MARK
                turn = await asyncio.to_thread(self._begin_turn, channel, key, stored)
                logger.info(
                    "conversation %s: message too long, no model call", turn.conversation_id
                )
                return await asyncio.to_thread(self._finish_turn, turn, TOO_LONG_REPLY, None)
            turn = await asyncio.to_thread(self._begin_turn, channel, key, text)
            if turn.status == "escalated":
                logger.info("conversation %s: escalated, no model call", turn.conversation_id)
                return await asyncio.to_thread(self._finish_turn, turn, ESCALATED_REPLY, None)
            reason = detect_triggers(text)
            if reason is not None:
                logger.info(
                    "conversation %s: escalation trigger, no model call", turn.conversation_id
                )
                return await asyncio.to_thread(self._finish_turn, turn, HANDOFF_REPLY, None, reason)
            vault = restore_vault(turn.vault_entries)
            ctx = SupportContext(
                session_factory=self._factory,
                kb=self._kb,
                vault=vault,
                conversation_id=str(turn.conversation_id),
                verified_orders=set(turn.verified_orders),
                failed_verifications=turn.failed_verifications,
            )
            session = PostgresAgentSession(
                self._factory, turn.conversation_id, max_items=self._max_items, redact=vault.mask
            )
            reply = await self._agent.reply(ctx, text, session=session)
            return await asyncio.to_thread(self._finish_turn, turn, reply, ctx)

    def history(
        self, channel: str, external_user_id: str, limit: int = 100
    ) -> list[tuple[str, str, datetime]]:
        """(role, text, time) of the customer's active conversation, oldest first.

        Only the conversation of this exact channel user id is read (by keyed hash), so one
        customer can never see another's messages. Empty when there is no active conversation.
        """
        key = self.user_key(external_user_id)
        with self._factory() as db:
            conv_id = db.scalars(
                select(Conversation.id).where(
                    Conversation.channel == channel,
                    Conversation.user_key == key,
                    Conversation.status.in_(ACTIVE_STATUSES),
                )
            ).first()
            if conv_id is None:
                return []
            rows = db.execute(
                select(Message.role, Message.content, Message.created_at)
                .where(Message.conversation_id == conv_id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            ).all()
        return [(role, content, at) for role, content, at in reversed(rows)]

    # --- sync database work (runs in a worker thread) ------------------------------------------

    def _begin_turn(self, channel: str, key: str, text: str) -> _Turn:
        try:
            return self._try_begin_turn(channel, key, text)
        except IntegrityError:
            # Another worker created the conversation at the same moment; it exists now.
            return self._try_begin_turn(channel, key, text)

    def _try_begin_turn(self, channel: str, key: str, text: str) -> _Turn:
        with self._factory() as db:
            now = db.execute(select(func.now())).scalar_one()
            conv = db.scalars(
                select(Conversation)
                .where(
                    Conversation.channel == channel,
                    Conversation.user_key == key,
                    Conversation.status.in_(ACTIVE_STATUSES),
                )
                .with_for_update()
            ).first()
            # Escalated conversations wait for staff (M6) and are not closed for being idle.
            if (
                conv is not None
                and conv.status == "open"
                and now - conv.last_message_at > self._idle
            ):
                conv.status = "closed"
                conv.closed_at = now
                db.flush()
                logger.info("conversation %s closed after idle period", conv.id)
                conv = None
            if conv is None:
                # A fresh conversation must not reset the verification limit (brute force).
                # max, not sum: each conversation already inherited the one before it.
                recent_failures = db.execute(
                    select(func.coalesce(func.max(Conversation.failed_verifications), 0)).where(
                        Conversation.channel == channel,
                        Conversation.user_key == key,
                        Conversation.last_message_at > now - VERIFICATION_FAILURE_WINDOW,
                    )
                ).scalar_one()
                conv = Conversation(
                    id=uuid.uuid4(),
                    channel=channel,
                    user_key=key,
                    status="open",
                    verified_orders=[],
                    failed_verifications=int(recent_failures),
                    last_message_at=now,
                )
                db.add(conv)
                db.flush()
            db.add(Message(conversation_id=conv.id, role="customer", content=text))
            conv.last_message_at = now
            entries = db.execute(
                select(PIIVaultEntry.placeholder, PIIVaultEntry.value).where(
                    PIIVaultEntry.conversation_id == conv.id
                )
            ).all()
            turn = _Turn(
                conversation_id=conv.id,
                status=conv.status,
                vault_entries={placeholder: value for placeholder, value in entries},
                verified_orders=list(conv.verified_orders or []),
                failed_verifications=conv.failed_verifications,
            )
            db.commit()
        return turn

    def _finish_turn(
        self,
        turn: _Turn,
        reply: str,
        ctx: SupportContext | None,
        escalate_reason: str | None = None,
    ) -> str:
        """Save the turn's state and reply; returns the reply the customer gets."""
        with self._factory() as db:
            conv = db.get(Conversation, turn.conversation_id, with_for_update=True)
            if conv is None:  # deleted by staff while the model was answering
                return reply
            if ctx is not None:
                # Only ever grow: a verified order stays verified, failures never reset mid-chat.
                # Failures are added as this turn's delta, so a concurrent turn's are not lost.
                conv.verified_orders = sorted(set(conv.verified_orders or []) | ctx.verified_orders)
                new_failures = max(0, ctx.failed_verifications - turn.failed_verifications)
                conv.failed_verifications += new_failures
                if new_failures and conv.failed_verifications >= MAX_VERIFICATION_ATTEMPTS:
                    escalate_reason, reply = "repeated_failure", HANDOFF_REPLY
                new_entries = [
                    {"conversation_id": conv.id, "placeholder": p, "value": v}
                    for p, v in ctx.vault.to_dict()["entries"].items()
                    if p not in turn.vault_entries
                ]
                if new_entries:
                    db.execute(insert(PIIVaultEntry).values(new_entries).on_conflict_do_nothing())
            db.add(Message(conversation_id=conv.id, role="assistant", content=reply))
            conv.last_message_at = db.execute(select(func.now())).scalar_one()
            db.flush()
            if escalate_reason is not None:
                escalate(db, conv.id, escalate_reason)
            db.commit()
        return reply
