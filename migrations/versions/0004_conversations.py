"""conversation memory: conversations, messages, pii_vault_entries, agent_session_items

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies: a migration must not change when the model module changes later.
CHANNELS = ("web", "whatsapp")
CONVERSATION_STATUSES = ("open", "escalated", "closed")
MESSAGE_ROLES = ("customer", "assistant", "human_agent")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _conversation_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["conversation_id"],
        ["conversations.id"],
        name=f"fk_{table}_conversation_id_conversations",
        ondelete="CASCADE",
    )


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("user_key", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'open'"), nullable=False),
        sa.Column(
            "verified_orders", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("failed_verifications", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "last_message_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
        sa.CheckConstraint(_in("channel", CHANNELS), name="ck_conversations_channel_valid"),
        sa.CheckConstraint(
            _in("status", CONVERSATION_STATUSES), name="ck_conversations_status_valid"
        ),
        sa.CheckConstraint(
            "failed_verifications >= 0",
            name="ck_conversations_failed_verifications_nonnegative",
        ),
    )
    op.create_index(
        "uq_conversations_active_user",
        "conversations",
        ["channel", "user_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('open', 'escalated')"),
    )
    op.create_table(
        "messages",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
        sa.CheckConstraint(_in("role", MESSAGE_ROLES), name="ck_messages_role_valid"),
        _conversation_fk("messages"),
    )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"])
    op.create_table(
        "pii_vault_entries",
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("placeholder", sa.String(32), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("conversation_id", "placeholder", name="pk_pii_vault_entries"),
        _conversation_fk("pii_vault_entries"),
    )
    op.create_table(
        "agent_session_items",
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("item", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("seq", name="pk_agent_session_items"),
        _conversation_fk("agent_session_items"),
    )
    op.create_index(
        "ix_agent_session_items_conversation_seq",
        "agent_session_items",
        ["conversation_id", "seq"],
    )


def downgrade() -> None:
    # Children first; their indexes go with them.
    op.drop_table("agent_session_items")
    op.drop_table("pii_vault_entries")
    op.drop_table("messages")
    op.drop_table("conversations")
