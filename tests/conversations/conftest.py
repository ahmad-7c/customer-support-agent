"""Fixtures for conversation memory: a committed world in real Postgres, cleaned up afterwards.

The service commits its own transactions, so these tests cannot use the rolled-back `session`
fixture. Every row they create is deleted again in teardown.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from tests.agent.fakes import FakeModel

SECRET = "test-user-key-secret-0123456789"  # noqa: S105 (fake test value)


@dataclass
class World:
    factory: Any
    email: str
    phone: str
    order_number: str

    def make_service(self, model: FakeModel, secret: str = SECRET) -> Any:
        from support_agent.agent.service import AgentService
        from support_agent.agent.support_agent import build_agent
        from support_agent.conversations.service import ConversationService
        from support_agent.kb.embedding import FakeEmbedder
        from support_agent.kb.rerank import PassthroughReranker
        from support_agent.kb.service import KnowledgeBase

        kb = KnowledgeBase(self.factory, FakeEmbedder(), PassthroughReranker(), min_score=0.3)
        return ConversationService(
            self.factory, AgentService(build_agent(model)), kb, user_key_secret=secret
        )

    def scalar(self, sql: str, **params: Any) -> Any:
        from sqlalchemy import text

        with self.factory() as db:
            return db.execute(text(sql), params).scalar()

    def rows(self, sql: str, **params: Any) -> list[Any]:
        from sqlalchemy import text

        with self.factory() as db:
            return list(db.execute(text(sql), params).all())

    def execute(self, sql: str, **params: Any) -> None:
        from sqlalchemy import text

        with self.factory() as db:
            db.execute(text(sql), params)
            db.commit()


@pytest.fixture
def world(engine: Any) -> Iterator[World]:
    from sqlalchemy import text

    from support_agent.db.session import make_session_factory
    from tests.db.helpers import make_address, make_customer, make_order

    factory = make_session_factory(engine)
    tag = uuid.uuid4().hex[:10]
    email = f"jane.{tag}@example.com"
    phone = f"+4420{10_000_000 + uuid.uuid4().int % 90_000_000}"
    order_number = f"ORD-{100_000 + uuid.uuid4().int % 900_000}"
    with factory() as db:
        customer = make_customer(email=email, phone=phone, full_name="Jane Doe")
        address = make_address(customer)
        order = make_order(customer, address, order_number=order_number, status="shipped")
        db.add_all([customer, address, order])
        db.commit()
        customer_id, address_id, order_id = customer.id, address.id, order.id
    try:
        yield World(factory, email, phone, order_number)
    finally:
        with factory() as db:
            db.execute(text("DELETE FROM conversations"))
            db.execute(text("DELETE FROM orders WHERE id = :i"), {"i": order_id})
            db.execute(text("DELETE FROM addresses WHERE id = :i"), {"i": address_id})
            db.execute(text("DELETE FROM customers WHERE id = :i"), {"i": customer_id})
            db.commit()
