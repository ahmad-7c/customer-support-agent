"""WhatsApp channel tables (M8).

- `whatsapp_events`: message ids already accepted. The primary key makes "have I seen this
  message?" an atomic `INSERT ... ON CONFLICT DO NOTHING`, so a retried webhook is processed once
  even across several server processes.
- `whatsapp_contacts`: the ONLY place a raw phone number is stored. It maps the keyed hash that
  identifies the customer everywhere else (`conversations.user_key`) to the number a human
  agent's reply must be sent to.
"""

from datetime import datetime

from sqlalchemy import DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from support_agent.db.base import Base, CreatedAt


class WhatsAppEvent(Base):
    __tablename__ = "whatsapp_events"
    __table_args__ = (Index("ix_whatsapp_events_created_at", "created_at"),)

    message_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WhatsAppContact(CreatedAt, Base):
    __tablename__ = "whatsapp_contacts"

    user_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    phone_e164: Mapped[str] = mapped_column(String(20))
