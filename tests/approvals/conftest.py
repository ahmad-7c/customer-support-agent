"""A committed shop world for approval and escalation tests (all of it is deleted again)."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.conversations.conftest import World
from tests.conversations.conftest import world as world  # re-exported fixture


@dataclass
class Shop:
    world: World
    _orders: list[tuple[Any, Any, Any]] = field(default_factory=list)

    @property
    def factory(self) -> Any:
        return self.world.factory

    def order(self, status: str = "paid", total_cents: int = 5500) -> str:
        from tests.db.helpers import make_address, make_customer, make_order

        number = f"ORD-{100_000 + uuid.uuid4().int % 900_000}"
        with self.factory() as db:
            customer = make_customer(email=f"c.{uuid.uuid4().hex[:10]}@example.com")
            address = make_address(customer)
            order = make_order(
                customer,
                address,
                order_number=number,
                status=status,
                total_cents=total_cents,
                subtotal_cents=total_cents - 500,
            )
            db.add_all([customer, address, order])
            db.commit()
            self._orders.append((order.id, address.id, customer.id))
        return number

    def conversation(self, status: str = "open") -> str:
        from support_agent.db.models.conversations import Conversation

        with self.factory() as db:
            conv = Conversation(
                id=uuid.uuid4(),
                channel="web",
                user_key=uuid.uuid4().hex,
                status=status,
                verified_orders=[],
                failed_verifications=0,
            )
            db.add(conv)
            db.commit()
            return str(conv.id)

    def ctx(self, conversation_id: str, verified: tuple[str, ...] = ()) -> Any:
        from support_agent.agent.context import SupportContext
        from support_agent.agent.pii import PIIVault
        from support_agent.kb.embedding import FakeEmbedder
        from support_agent.kb.rerank import PassthroughReranker
        from support_agent.kb.service import KnowledgeBase

        kb = KnowledgeBase(self.factory, FakeEmbedder(), PassthroughReranker(), min_score=0.3)
        return SupportContext(
            session_factory=self.factory,
            kb=kb,
            vault=PIIVault(),
            conversation_id=conversation_id,
            verified_orders=set(verified),
        )

    def pending(self, conversation_id: str, order_number: str, kind: str, **payload: Any) -> str:
        """Insert a pending approval request directly; returns its id."""
        import json

        request_id = str(uuid.uuid4())
        self.world.execute(
            "INSERT INTO approval_requests (id, conversation_id, order_id, kind, payload,"
            " customer_reason, status) VALUES (:id, :c, (SELECT id FROM orders WHERE"
            " order_number = :n), :k, CAST(:p AS jsonb), 'because', 'pending')",
            id=request_id,
            c=conversation_id,
            n=order_number,
            k=kind,
            p=json.dumps(payload),
        )
        return request_id

    def order_status(self, order_number: str) -> str:
        return str(
            self.world.scalar("SELECT status FROM orders WHERE order_number = :n", n=order_number)
        )

    def refunds(self, order_number: str) -> int:
        return int(
            self.world.scalar(
                "SELECT count(*) FROM refunds WHERE order_id ="
                " (SELECT id FROM orders WHERE order_number = :n)",
                n=order_number,
            )
        )

    def request_row(self, request_id: str) -> Any:
        rows = self.world.rows(
            "SELECT status, decided_by, decision_note, error, decided_at, kind, payload"
            " FROM approval_requests WHERE id = :i",
            i=request_id,
        )
        return rows[0] if rows else None

    def count(self, table: str) -> int:
        assert table in {"approval_requests", "escalations", "refunds"}
        return int(self.world.scalar(f"SELECT count(*) FROM {table}"))  # noqa: S608


@pytest.fixture
def shop(world: World) -> Iterator[Shop]:  # noqa: F811
    s = Shop(world)
    try:
        yield s
    finally:
        world.execute("DELETE FROM approval_requests")
        world.execute("DELETE FROM escalations")
        for order_id, address_id, customer_id in s._orders:  # noqa: SLF001
            world.execute("DELETE FROM refunds WHERE order_id = :i", i=order_id)
            world.execute("DELETE FROM orders WHERE id = :i", i=order_id)
            world.execute("DELETE FROM addresses WHERE id = :i", i=address_id)
            world.execute("DELETE FROM customers WHERE id = :i", i=customer_id)
