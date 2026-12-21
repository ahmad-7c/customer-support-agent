"""human approval queue and escalations: approval_requests, escalations

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies: a migration must not change when the model module changes later.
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


def _id() -> sa.Column[object]:
    return sa.Column(
        "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _conversation_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["conversation_id"],
        ["conversations.id"],
        name=f"fk_{table}_conversation_id_conversations",
        ondelete="CASCADE",
    )


def upgrade() -> None:
    op.create_table(
        "approval_requests",
        _id(),
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("payload", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("customer_reason", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_approval_requests"),
        sa.CheckConstraint(_in("kind", APPROVAL_KINDS), name="ck_approval_requests_kind_valid"),
        sa.CheckConstraint(
            _in("status", APPROVAL_STATUSES), name="ck_approval_requests_status_valid"
        ),
        _conversation_fk("approval_requests"),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_approval_requests_order_id_orders"
        ),
    )
    op.create_index(
        "ix_approval_requests_conversation_id", "approval_requests", ["conversation_id"]
    )
    op.create_index(
        "ix_approval_requests_status_created_at", "approval_requests", ["status", "created_at"]
    )
    op.create_index(
        "uq_approval_requests_pending_order_kind",
        "approval_requests",
        ["order_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "escalations",
        _id(),
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("reason", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'open'"), nullable=False),
        sa.Column("resolved_by", sa.String(64), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_escalations"),
        sa.CheckConstraint(_in("reason", ESCALATION_REASONS), name="ck_escalations_reason_valid"),
        sa.CheckConstraint(_in("status", ESCALATION_STATUSES), name="ck_escalations_status_valid"),
        _conversation_fk("escalations"),
    )
    op.create_index("ix_escalations_conversation_id", "escalations", ["conversation_id"])
    op.create_index(
        "uq_escalations_open_conversation",
        "escalations",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    op.drop_table("escalations")
    op.drop_table("approval_requests")
