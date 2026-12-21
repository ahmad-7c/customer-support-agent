"""Data retention (M9): delete what nobody needs any more, keep anything a human may still need.

Run by hand or from a daily cron / scheduled task:

    uv run python -m support_agent.maintenance

What goes:
- `closed` conversations whose last activity is older than `RETENTION_MESSAGE_DAYS` (180),
  together with their messages, PII vault, agent history and resolved escalations
  (all `ON DELETE CASCADE`). Decided approval requests are audit records and stay: only their
  link to the deleted conversation is cleared (`ON DELETE SET NULL`);
- WhatsApp phone numbers (`whatsapp_contacts`) no conversation refers to any more, once older
  than the same window;
- webhook dedupe ids (`whatsapp_events`) older than `RETENTION_WHATSAPP_EVENT_DAYS` (7): replay
  protection only needs minutes.

What always stays: `open` and `escalated` conversations, and any conversation with a `pending`
approval request or an `open` escalation. Store data (orders, refunds) is never touched here.
"""

import argparse
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, Delete, and_, delete, exists, func, select
from sqlalchemy.orm import Session

from support_agent.db.models.approvals import ApprovalRequest, Escalation
from support_agent.db.models.conversations import Conversation
from support_agent.db.models.whatsapp import WhatsAppContact, WhatsAppEvent

logger = logging.getLogger(__name__)

DEFAULT_MESSAGE_DAYS = 180
DEFAULT_WHATSAPP_EVENT_DAYS = 7


@dataclass(frozen=True)
class PurgeReport:
    conversations: int
    whatsapp_contacts: int
    whatsapp_events: int


def _deleted(db: Session, statement: Delete) -> int:
    result = cast("CursorResult[Any]", db.execute(statement))
    return int(result.rowcount)


def purge(
    db: Session,
    now: datetime,
    *,
    message_days: int = DEFAULT_MESSAGE_DAYS,
    whatsapp_event_days: int = DEFAULT_WHATSAPP_EVENT_DAYS,
) -> PurgeReport:
    """Delete expired rows in the caller's transaction (the caller commits)."""
    message_cutoff = now - timedelta(days=message_days)
    pending_approval = exists().where(
        ApprovalRequest.conversation_id == Conversation.id, ApprovalRequest.status == "pending"
    )
    open_escalation = exists().where(
        Escalation.conversation_id == Conversation.id, Escalation.status == "open"
    )
    conversations = _deleted(
        db,
        delete(Conversation)
        .where(
            Conversation.status == "closed",
            # Postgres GREATEST skips NULLs: the later of "closed" and "last message".
            func.greatest(Conversation.closed_at, Conversation.last_message_at) < message_cutoff,
            ~pending_approval,
            ~open_escalation,
        )
        .execution_options(synchronize_session=False),
    )
    contacts = _deleted(
        db,
        delete(WhatsAppContact)
        .where(
            WhatsAppContact.created_at < message_cutoff,
            ~exists().where(
                and_(
                    Conversation.channel == "whatsapp",
                    Conversation.user_key == WhatsAppContact.user_key,
                )
            ),
        )
        .execution_options(synchronize_session=False),
    )
    events = _deleted(
        db,
        delete(WhatsAppEvent)
        .where(WhatsAppEvent.created_at < now - timedelta(days=whatsapp_event_days))
        .execution_options(synchronize_session=False),
    )
    return PurgeReport(conversations, contacts, events)


def main(argv: list[str] | None = None) -> int:
    """CLI: purge with the windows from `Settings` (or the ones given) and commit."""
    from support_agent.config import get_settings
    from support_agent.db.session import make_session_factory
    from support_agent.logging_setup import configure_logging

    settings = get_settings()
    parser = argparse.ArgumentParser(prog="python -m support_agent.maintenance")
    parser.add_argument("--message-days", type=int, default=settings.retention_message_days)
    parser.add_argument(
        "--whatsapp-event-days", type=int, default=settings.retention_whatsapp_event_days
    )
    args = parser.parse_args(argv)
    if args.message_days < 1 or args.whatsapp_event_days < 1:
        parser.error("retention windows must be at least 1 day")
    configure_logging()
    with make_session_factory()() as db:
        now = db.execute(select(func.now())).scalar_one()
        report = purge(
            db,
            now,
            message_days=args.message_days,
            whatsapp_event_days=args.whatsapp_event_days,
        )
        db.commit()
    logger.info(
        "retention purge done: %d conversations, %d WhatsApp contacts, %d webhook ids deleted",
        report.conversations,
        report.whatsapp_contacts,
        report.whatsapp_events,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
