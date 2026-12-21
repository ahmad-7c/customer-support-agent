"""Per-conversation state the tools see. It lives on the server and is never sent to the model."""

from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from support_agent.agent.pii import PIIVault
from support_agent.kb.service import KnowledgeBase


@dataclass
class SupportContext:
    """`verified_orders` holds the order numbers this customer has proven they own.

    Verification is per order: proving ownership of one order reveals nothing about another.
    """

    session_factory: Callable[[], Session]
    kb: KnowledgeBase
    vault: PIIVault
    conversation_id: str
    verified_orders: set[str] = field(default_factory=set)
    failed_verifications: int = 0
