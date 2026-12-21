"""WhatsApp channel: whatsapp_events (dedupe) and whatsapp_contacts (reply routing)

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_events",
        sa.Column("message_id", sa.String(200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("message_id", name="pk_whatsapp_events"),
    )
    op.create_index("ix_whatsapp_events_created_at", "whatsapp_events", ["created_at"])
    op.create_table(
        "whatsapp_contacts",
        sa.Column("user_key", sa.String(64), nullable=False),
        sa.Column("phone_e164", sa.String(20), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("user_key", name="pk_whatsapp_contacts"),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_contacts")
    op.drop_table("whatsapp_events")
