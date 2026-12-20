"""When a conversation goes to a human (agent-safety rule 6), and how it gets there.

`detect_triggers` runs on the customer's raw text *before* any model call: plain rules, no LLM,
so they cost nothing, cannot be talked out of by a prompt injection, and work even when every
provider is down. The model can still escalate on its own with the `escalate_to_human` tool
(e.g. for out-of-policy requests), and the conversation service escalates after repeated failed
verification.

`escalate` is the one writer: it opens an escalation row (at most one open per conversation,
guarded by a partial unique index) and marks the conversation `escalated`, so later messages go
to the human desk instead of the model.
"""

import logging
import re
import uuid

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from support_agent.db.models.approvals import ESCALATION_REASONS, Escalation
from support_agent.db.models.conversations import Conversation

logger = logging.getLogger(__name__)

_FLAGS = re.IGNORECASE

_LEGAL_SAFETY = re.compile(
    r"\b(?:lawyers?|attorneys?|solicitors?|sue|suing|sued|lawsuit|legal\s+action|court\s+case|"
    r"small\s+claims|trading\s+standards|fire|caught\s+fire|on\s+fire|burn(?:s|ed|t)?|"
    r"injur(?:y|ies|ed)|hurt\s+(?:my|me|him|her)|unsafe|dangerous|hazard(?:ous)?|"
    r"electric(?:al)?\s+shock|electrocuted|poison(?:ed|ing)?|choking|explod(?:e|ed)|smok(?:e|ing))\b",
    _FLAGS,
)

_HUMAN = r"(?:human|person|people|someone|somebody|agent|representative|rep|manager|staff)"
_CUSTOMER_REQUEST = re.compile(
    "|".join(
        [
            # "talk to a human", "speak with a real person", "chat to an agent"
            rf"\b(?:talk|speak|chat)\s+(?:to|with)\s+(?:a|an|the|your)?\s*(?:real\s+|live\s+)?{_HUMAN}\b",
            # "get me a human", "connect me to an agent", "transfer me"
            rf"\b(?:get|give|connect|put|transfer)\s+me\b[\w\s]{{0,20}}?\b{_HUMAN}\b",
            r"\btransfer\s+me\b",
            r"\b(?:real|live|actual)\s+(?:human|person|agent)\b",
            r"\bhuman\s+(?:agent|being|support)\b",
            # a bare "agent please" / "human!" / "operator"
            r"^\W*(?:an?\s+)?(?:human|agent|operator|representative)(?:\s+please)?\W*$",
            r"^\W*(?:please\s+)?(?:agent|human|operator)\s+please\W*$",
        ]
    ),
    _FLAGS,
)

_STRONG_NEGATIVE = re.compile(
    r"\b(?:worst|scam(?:mers?|med)?|fraud(?:sters?|ulent)?|furious|disgusting|disgraceful|"
    r"pathetic|useless|outrageous|appalling|horrible|livid|thieves|rip[\s-]?off)\b",
    _FLAGS,
)
_SHOUTING = re.compile(r"!{2,}")
_NEGATIVE_THRESHOLD = 2


def detect_triggers(text: str) -> str | None:
    """The escalation reason for this message, or None for an ordinary one.

    Legal and safety topics win over everything else; a single mild complaint never escalates
    (strong sentiment needs two signals, e.g. "worst" + "scam", or "furious" + "!!").
    """
    if not text.strip():
        return None
    if _LEGAL_SAFETY.search(text):
        return "legal_safety"
    if _CUSTOMER_REQUEST.search(text):
        return "customer_request"
    score = len(_STRONG_NEGATIVE.findall(text)) + (1 if _SHOUTING.search(text) else 0)
    if score >= _NEGATIVE_THRESHOLD:
        return "negative_sentiment"
    return None


def normalise_reason(reason: str) -> str:
    """A known reason as is; anything else (free text from the model) becomes agent_decision."""
    value = reason.strip().lower()
    return value if value in ESCALATION_REASONS else "agent_decision"


def escalate(db: Session, conversation_id: uuid.UUID, reason: str) -> bool:
    """Open an escalation and mark the conversation escalated. Does not commit.

    Idempotent: if the conversation already has an open escalation, nothing new is created.
    Returns True when a new escalation was opened.
    """
    reason = normalise_reason(reason)
    created = db.execute(
        insert(Escalation)
        .values(id=uuid.uuid4(), conversation_id=conversation_id, reason=reason, status="open")
        .on_conflict_do_nothing(
            index_elements=["conversation_id"], index_where=Escalation.status == "open"
        )
        .returning(Escalation.id)
    ).scalar_one_or_none()
    db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.status == "open")
        .values(status="escalated")
    )
    if created is not None:
        logger.info("conversation %s escalated (%s)", conversation_id, reason)
    return created is not None
