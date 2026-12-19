"""commerce schema: customers, products, orders, shipments, returns, refunds

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column(
        "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


ORDER_STATUSES = ("pending", "paid", "processing", "shipped", "delivered", "cancelled", "refunded")
SHIPMENT_STATUSES = (
    "label_created",
    "in_transit",
    "out_for_delivery",
    "delivered",
    "exception",
    "returned",
)
RETURN_STATUSES = ("requested", "approved", "received", "rejected")
REFUND_STATUSES = ("pending", "approved", "processed", "rejected")


def upgrade() -> None:
    op.create_table(
        "customers",
        _id(),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("phone", sa.String(32)),
        sa.Column("full_name", sa.String(200), nullable=False),
        _created_at(),
        sa.CheckConstraint("email = lower(email)", name="email_lowercase"),
        sa.UniqueConstraint("email"),
    )
    op.create_table(
        "addresses",
        _id(),
        sa.Column(
            "customer_id",
            UUID(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line1", sa.String(200), nullable=False),
        sa.Column("line2", sa.String(200)),
        sa.Column("city", sa.String(100), nullable=False),
        sa.Column("region", sa.String(100)),
        sa.Column("postal_code", sa.String(20), nullable=False),
        sa.Column("country", sa.String(2), nullable=False),
        _created_at(),
        sa.CheckConstraint("char_length(country) = 2", name="country_iso2"),
    )
    op.create_index("ix_addresses_customer_id", "addresses", ["customer_id"])
    op.create_table(
        "products",
        _id(),
        sa.Column("sku", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(2000)),
        sa.Column("price_cents", sa.Integer, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("active", sa.Boolean, server_default=sa.text("true"), nullable=False),
        _created_at(),
        sa.CheckConstraint("price_cents >= 0", name="price_nonnegative"),
        sa.CheckConstraint("char_length(currency) = 3", name="currency_iso3"),
        sa.UniqueConstraint("sku"),
    )
    op.create_table(
        "inventory",
        sa.Column(
            "product_id",
            UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("quantity_on_hand", sa.Integer, nullable=False),
        sa.Column("quantity_reserved", sa.Integer, server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("quantity_on_hand >= 0", name="on_hand_nonnegative"),
        sa.CheckConstraint("quantity_reserved >= 0", name="reserved_nonnegative"),
        sa.CheckConstraint("quantity_reserved <= quantity_on_hand", name="reserved_within_on_hand"),
    )
    op.create_table(
        "orders",
        _id(),
        sa.Column("order_number", sa.String(32), nullable=False),
        sa.Column(
            "customer_id",
            UUID(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "shipping_address_id",
            UUID(as_uuid=True),
            sa.ForeignKey("addresses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("subtotal_cents", sa.Integer, nullable=False),
        sa.Column("shipping_cents", sa.Integer, nullable=False),
        sa.Column("total_cents", sa.Integer, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        _created_at(),
        sa.CheckConstraint("order_number ~ '^ORD-[0-9]{6}$'", name="order_number_format"),
        sa.CheckConstraint(_in("status", ORDER_STATUSES), name="status_valid"),
        sa.CheckConstraint(
            "subtotal_cents >= 0 AND shipping_cents >= 0", name="amounts_nonnegative"
        ),
        sa.CheckConstraint(
            "total_cents = subtotal_cents + shipping_cents", name="total_matches_parts"
        ),
        sa.CheckConstraint("char_length(currency) = 3", name="currency_iso3"),
        sa.UniqueConstraint("order_number"),
    )
    op.create_index("ix_orders_customer_id", "orders", ["customer_id"])
    op.create_table(
        "order_items",
        _id(),
        sa.Column(
            "order_id",
            UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price_cents", sa.Integer, nullable=False),
        sa.CheckConstraint("quantity > 0", name="quantity_positive"),
        sa.CheckConstraint("unit_price_cents >= 0", name="price_nonnegative"),
        sa.UniqueConstraint("order_id", "product_id"),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_table(
        "shipments",
        _id(),
        sa.Column(
            "order_id",
            UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("carrier", sa.String(50), nullable=False),
        sa.Column("tracking_number", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("shipped_at", sa.DateTime(timezone=True)),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.CheckConstraint(_in("status", SHIPMENT_STATUSES), name="status_valid"),
        sa.UniqueConstraint("tracking_number"),
    )
    op.create_index("ix_shipments_order_id", "shipments", ["order_id"])
    op.create_table(
        "returns",
        _id(),
        sa.Column(
            "order_item_id",
            UUID(as_uuid=True),
            sa.ForeignKey("order_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        _created_at(),
        sa.CheckConstraint("quantity > 0", name="quantity_positive"),
        sa.CheckConstraint(_in("status", RETURN_STATUSES), name="status_valid"),
    )
    op.create_index("ix_returns_order_item_id", "returns", ["order_item_id"])
    op.create_table(
        "refunds",
        _id(),
        sa.Column(
            "order_id",
            UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "return_id",
            UUID(as_uuid=True),
            sa.ForeignKey("returns.id", ondelete="RESTRICT"),
        ),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        _created_at(),
        sa.CheckConstraint("amount_cents > 0", name="amount_positive"),
        sa.CheckConstraint(_in("status", REFUND_STATUSES), name="status_valid"),
    )
    op.create_index("ix_refunds_order_id", "refunds", ["order_id"])


def downgrade() -> None:
    # children first; statuses are CHECKed strings so there are no enum types to drop
    for table in (
        "refunds",
        "returns",
        "shipments",
        "order_items",
        "orders",
        "inventory",
        "products",
        "addresses",
        "customers",
    ):
        op.drop_table(table)
