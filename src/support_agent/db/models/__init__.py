"""All models; importing this package registers every table on `Base.metadata`."""

from support_agent.db.models.approvals import ApprovalRequest, Escalation
from support_agent.db.models.catalog import Inventory, Product
from support_agent.db.models.conversations import (
    AgentSessionItem,
    Conversation,
    Message,
    PIIVaultEntry,
)
from support_agent.db.models.customers import Address, Customer
from support_agent.db.models.fulfilment import Refund, Return, Shipment
from support_agent.db.models.knowledge import KBChunk, KBDocument
from support_agent.db.models.orders import Order, OrderItem
from support_agent.db.models.whatsapp import WhatsAppContact, WhatsAppEvent

__all__ = [
    "Address",
    "AgentSessionItem",
    "ApprovalRequest",
    "Conversation",
    "Customer",
    "Escalation",
    "Inventory",
    "KBChunk",
    "KBDocument",
    "Message",
    "Order",
    "OrderItem",
    "PIIVaultEntry",
    "Product",
    "Refund",
    "Return",
    "Shipment",
    "WhatsAppContact",
    "WhatsAppEvent",
]
