"""How a human agent's reply reaches the customer: a hook the channels plug into.

Storing a human reply calls `Notifier.human_reply(...)` after the transaction commits. The web
chat (M7) can poll the transcript instead; WhatsApp (M8) will send the text through its API.
Until a channel registers a real notifier, `NoopNotifier` keeps the reply in the transcript only.
"""

import logging
import uuid
from typing import Protocol

logger = logging.getLogger(__name__)


class Notifier(Protocol):
    def human_reply(self, channel: str, conversation_id: uuid.UUID, text: str) -> None:
        """Deliver `text` (already stored) to the customer of this conversation."""


class NoopNotifier:
    """Delivers nothing: the customer sees the reply when their channel next fetches it."""

    def human_reply(self, channel: str, conversation_id: uuid.UUID, text: str) -> None:
        logger.debug("no notifier for %s; human reply stays in the transcript", channel)
