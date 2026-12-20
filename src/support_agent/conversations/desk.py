"""The human desk (M6): what staff do with escalated conversations.

List escalations, read a raw transcript, reply as a human (`human_agent` message, then the
notifier delivers it), and resolve: open escalations are closed and the conversation goes back
to `open`, so the AI agent answers the customer's next message again.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from support_agent.conversations.notifier import NoopNotifier, Notifier
from support_agent.db.models import Conversation, Escalation, Message

logger = logging.getLogger(__name__)


class ConversationNotFound(Exception):  # noqa: N818 - name fixed by the public API
    pass


class EscalationOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    channel: str
    reason: str
    status: str
    created_at: datetime
    resolved_by: str | None
    resolved_at: datetime | None


class MessageOut(BaseModel):
    role: str
    content: str
    created_at: datetime


class TranscriptOut(BaseModel):
    id: uuid.UUID
    channel: str
    status: str
    created_at: datetime
    messages: list[MessageOut]


class HumanDesk:
    def __init__(
        self, session_factory: Callable[[], Session], notifier: Notifier | None = None
    ) -> None:
        self._factory = session_factory
        self._notifier: Notifier = notifier or NoopNotifier()

    def escalations(self, status: str | None = "open", limit: int = 200) -> list[EscalationOut]:
        with self._factory() as db:
            query = (
                select(Escalation, Conversation.channel)
                .join(Conversation, Conversation.id == Escalation.conversation_id)
                .order_by(Escalation.created_at, Escalation.id)
                .limit(limit)
            )
            if status is not None:
                query = query.where(Escalation.status == status)
            return [
                EscalationOut(
                    id=e.id,
                    conversation_id=e.conversation_id,
                    channel=channel,
                    reason=e.reason,
                    status=e.status,
                    created_at=e.created_at,
                    resolved_by=e.resolved_by,
                    resolved_at=e.resolved_at,
                )
                for e, channel in db.execute(query).all()
            ]

    def transcript(self, conversation_id: uuid.UUID) -> TranscriptOut:
        with self._factory() as db:
            conv = db.get(Conversation, conversation_id)
            if conv is None:
                raise ConversationNotFound(str(conversation_id))
            messages = db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at, Message.id)
            ).all()
            return TranscriptOut(
                id=conv.id,
                channel=conv.channel,
                status=conv.status,
                created_at=conv.created_at,
                messages=[
                    MessageOut(role=m.role, content=m.content, created_at=m.created_at)
                    for m in messages
                ],
            )

    def reply(self, conversation_id: uuid.UUID, author: str, text: str) -> MessageOut:
        """Store a human agent's reply, then hand it to the channel's notifier."""
        with self._factory() as db:
            conv = db.get(Conversation, conversation_id, with_for_update=True)
            if conv is None:
                raise ConversationNotFound(str(conversation_id))
            message = Message(conversation_id=conv.id, role="human_agent", content=text)
            db.add(message)
            conv.last_message_at = db.execute(select(func.now())).scalar_one()
            db.flush()
            out = MessageOut(
                role=message.role, content=message.content, created_at=message.created_at
            )
            channel = conv.channel
            db.commit()
        logger.info("conversation %s: human reply by %s", conversation_id, author)
        try:
            self._notifier.human_reply(channel, conversation_id, text)
        except Exception as exc:  # delivery is best effort; the reply is safely stored
            logger.error(
                "conversation %s: notifier failed (%s)", conversation_id, type(exc).__name__
            )
        return out

    def resolve(self, conversation_id: uuid.UUID, resolved_by: str | None = None) -> TranscriptOut:
        """Close open escalations and give the conversation back to the AI agent."""
        with self._factory() as db:
            conv = db.get(Conversation, conversation_id, with_for_update=True)
            if conv is None:
                raise ConversationNotFound(str(conversation_id))
            now = db.execute(select(func.now())).scalar_one()
            db.execute(
                update(Escalation)
                .where(Escalation.conversation_id == conv.id, Escalation.status == "open")
                .values(status="resolved", resolved_at=now, resolved_by=resolved_by)
            )
            if conv.status == "escalated":
                conv.status = "open"
                conv.last_message_at = now
            db.commit()
        logger.info("conversation %s resolved", conversation_id)
        return self.transcript(conversation_id)
