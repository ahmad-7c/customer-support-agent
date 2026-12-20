"""Customer-safe read models: whitelisted fields only, no ids, emails, phones or street lines."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProductOut(_Out):
    sku: str
    name: str
    price_cents: int
    currency: str
    in_stock: bool


class OrderItemOut(_Out):
    sku: str
    name: str
    quantity: int
    unit_price_cents: int


class ShipmentOut(_Out):
    carrier: str
    tracking_number: str
    status: str
    shipped_at: datetime | None
    delivered_at: datetime | None
    eta: datetime | None


class ReturnOut(_Out):
    sku: str
    quantity: int
    reason: str
    status: str


class OrderOut(_Out):
    order_number: str
    status: str
    created_at: datetime
    currency: str
    subtotal_cents: int
    shipping_cents: int
    total_cents: int
    items: list[OrderItemOut]
    shipments: list[ShipmentOut]
    ship_to_city: str
    ship_to_country: str
