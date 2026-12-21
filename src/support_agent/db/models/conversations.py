"""Conversation memory (M5): one row per chat thread, its transcript, PII vault and agent history.

Two copies of the chat exist on purpose:
- `messages` holds the raw text, for human staff only. It is never sent to a model.
- `agent_session_items` holds the OpenAI Agents SDK history, which **is** replayed to the model,
  so it holds masked text only (agent-safety rule 8).

`pii_vault_entries` maps placeholders (`[EMAIL_1]`) back to the real values, server-side.
Customers are identified by `user_key`, a keyed hash of the channel user id, never the raw id.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from support_agent.db.base import Base, CreatedAt, UUIDPrimaryKey

CHANNELS = ("web", "whatsapp")
CONVERSATION_STATUSES = ("open", "escalated", "closed")
ACTIVE_STATUSES = ("open", "escalated")
MESSAGE_ROLES = ("customer", "assistant", "human_agent")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class Conversation(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(_in("channel", CHANNELS), name="channel_valid"),
        CheckConstraint(_in("status", CONVERSATION_STATUSES), name="status_valid"),
        CheckConstraint("failed_verifications >= 0", name="failed_verifications_nonnegative"),
        # At most one active thread per customer and channel, even under concurrent requests.
        Index(
            "uq_conversations_active_user",
            "channel",
            "user_key",
            unique=True,
            postgresql_where=text("status IN ('open', 'escalated')"),
        ),
    )

    channel: Mapped[str] = mapped_column(String(20))
    # HMAC-SHA256 hex of the channel's user id (e.g. a phone number), keyed by USER_KEY_SECRET.
    user_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'open'"))
    # Order numbers this customer has proven they own in this conversation.
    verified_orders: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    failed_verifications: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Message(UUIDPrimaryKey, Base):
    """The raw transcript for human staff. Never replayed to a model."""

    __tablename__ = "messages"
    __table_args__ = (CheckConstraint(_in("role", MESSAGE_ROLES), name="role_valid"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    # clock_timestamp(), not now(): two messages written in one transaction still sort in order.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )


class PIIVaultEntry(CreatedAt, Base):
    """One placeholder -> real value pair. Stays on the server; only placeholders reach a model."""

    __tablename__ = "pii_vault_entries"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    placeholder: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class AgentSessionItem(Base):
    """One OpenAI Agents SDK input item (masked), in insertion order (`seq`)."""

    __tablename__ = "agent_session_items"
    __table_args__ = (Index("ix_agent_session_items_conversation_seq", "conversation_id", "seq"),)

    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE")
    )
    item: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
