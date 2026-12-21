"""Human approval queue and escalations (M6, agent-safety rules 1 and 6).

- `approval_requests`: what the agent asked a human to do (refund, cancellation, address change).
  The agent can only INSERT a `pending` row. Only `ApprovalService`, triggered by a human in the
  admin page, moves it to `executed` (the store action ran), `failed` (the store refused) or
  `rejected`. At most one `pending` request per order and kind, enforced by a partial unique index.
- `escalations`: a conversation handed to a human. At most one `open` escalation per conversation.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from support_agent.db.base import Base, CreatedAt, UUIDPrimaryKey

APPROVAL_KINDS = ("refund", "cancellation", "address_change")
APPROVAL_STATUSES = ("pending", "executed", "rejected", "failed")
ESCALATION_REASONS = (
    "customer_request",
    "legal_safety",
    "negative_sentiment",
    "repeated_failure",
    "out_of_policy",
    "agent_decision",
)
ESCALATION_STATUSES = ("open", "resolved")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class ApprovalRequest(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint(_in("kind", APPROVAL_KINDS), name="kind_valid"),
        CheckConstraint(_in("status", APPROVAL_STATUSES), name="status_valid"),
        # One open request per order and kind: asking twice must not queue two refunds.
        Index(
            "uq_approval_requests_pending_order_kind",
            "order_id",
            "kind",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_approval_requests_status_created_at", "status", "created_at"),
    )

    # NULL once the retention purge deleted the conversation: the decision itself is an audit
    # record and outlives the chat (SET NULL, not CASCADE). Pending requests always have one.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"))
    kind: Mapped[str] = mapped_column(String(20))
    # What to execute once approved, e.g. {"amount_cents": 1000, "reason": "..."}.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    customer_reason: Mapped[str] = mapped_column(Text, server_default=text("''"))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"))
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decision_note: Mapped[str | None] = mapped_column(Text)
    # Why the store refused an approved action (status `failed`).
    error: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Escalation(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "escalations"
    __table_args__ = (
        CheckConstraint(_in("reason", ESCALATION_REASONS), name="reason_valid"),
        CheckConstraint(_in("status", ESCALATION_STATUSES), name="status_valid"),
        Index(
            "uq_escalations_open_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    reason: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'open'"))
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
