import uuid

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from support_agent.db.base import Base, CreatedAt, UUIDPrimaryKey


class Customer(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "customers"
    __table_args__ = (
        # emails are stored lower-case so lookups and the unique index are case-insensitive
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    email: Mapped[str] = mapped_column(String(320), unique=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    full_name: Mapped[str] = mapped_column(String(200))

    addresses: Mapped[list["Address"]] = relationship(back_populates="customer")


class Address(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "addresses"
    __table_args__ = (CheckConstraint("char_length(country) = 2", name="country_iso2"),)

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    line1: Mapped[str] = mapped_column(String(200))
    line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(String(2))

    customer: Mapped[Customer] = relationship(back_populates="addresses")
