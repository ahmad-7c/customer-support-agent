"""approval_requests outlive their conversation: conversation_id nullable, ON DELETE SET NULL

The retention purge (M9) deletes old closed conversations. A decided approval request (who
approved which refund, when) is an audit record and must stay, so deleting its conversation now
only clears the link instead of cascading. Pending requests never lose their conversation: the
purge keeps any conversation with a pending request.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK = "fk_approval_requests_conversation_id_conversations"


def _recreate_fk(ondelete: str) -> None:
    op.drop_constraint(FK, "approval_requests", type_="foreignkey")
    op.create_foreign_key(
        FK, "approval_requests", "conversations", ["conversation_id"], ["id"], ondelete=ondelete
    )


def upgrade() -> None:
    op.alter_column("approval_requests", "conversation_id", nullable=True)
    _recreate_fk("SET NULL")


def downgrade() -> None:
    # Audit rows whose conversation was purged cannot satisfy NOT NULL again; they are dropped.
    op.execute("DELETE FROM approval_requests WHERE conversation_id IS NULL")
    _recreate_fk("CASCADE")
    op.alter_column("approval_requests", "conversation_id", nullable=False)
