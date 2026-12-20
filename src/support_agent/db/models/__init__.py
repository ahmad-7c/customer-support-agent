"""All models; importing this package registers every table on `Base.metadata`."""

from support_agent.db.models.catalog import Inventory, Product
from support_agent.db.models.customers import Address, Customer
from support_agent.db.models.fulfilment import Refund, Return, Shipment
from support_agent.db.models.knowledge import KBChunk, KBDocument
from support_agent.db.models.orders import Order, OrderItem

__all__ = [
    "Address",
    "Customer",
    "Inventory",
    "KBChunk",
    "KBDocument",
    "Order",
    "OrderItem",
    "Product",
    "Refund",
    "Return",
    "Shipment",
]
