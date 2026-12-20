"""ConversationService escalates before the model on a trigger, and after repeated failure."""

import asyncio
from typing import Any

import pytest

from tests.agent.fakes import Call, FakeModel, Say
from tests.approvals.conftest import Shop

pytestmark = pytest.mark.integration


def _send(svc: Any, text: str, user: str = "user-1") -> str:
    return asyncio.run(svc.handle_message("web", user, text))  # type: ignore[no-any-return]


def _escalations(shop: Shop) -> list[Any]:
    return [tuple(r) for r in shop.world.rows("SELECT reason, status FROM escalations")]


def test_explicit_request_escalates_without_calling_the_model(shop: Shop) -> None:
    model = FakeModel([Say("should never be said")])
    svc = shop.world.make_service(model)
    reply = _send(svc, "I want to talk to a human")
    assert model.calls == 0
    assert "human" in reply.lower()
    assert _escalations(shop) == [("customer_request", "open")]
    assert shop.world.scalar("SELECT status FROM conversations") == "escalated"
    roles = [r[0] for r in shop.world.rows("SELECT role FROM messages ORDER BY created_at, id")]
    assert roles == ["customer", "assistant"]


def test_legal_topic_escalates_with_its_own_reason(shop: Shop) -> None:
    model = FakeModel([Say("no")])
    svc = shop.world.make_service(model)
    _send(svc, "I will sue you, the charger caught fire")
    assert model.calls == 0
    assert _escalations(shop) == [("legal_safety", "open")]


def test_anger_escalates(shop: Shop) -> None:
    svc = shop.world.make_service(FakeModel([Say("no")]))
    _send(svc, "worst shop ever, a scam, I am furious")
    assert _escalations(shop) == [("negative_sentiment", "open")]


def test_later_messages_in_an_escalated_chat_stay_with_the_human(shop: Shop) -> None:
    model = FakeModel([Say("no")])
    svc = shop.world.make_service(model)
    _send(svc, "talk to a human")
    _send(svc, "hello? anyone?")
    assert model.calls == 0
    assert len(_escalations(shop)) == 1  # no second escalation for the same chat


def test_call_me_back_is_not_an_escalation(shop: Shop) -> None:
    model = FakeModel([Say("Sure, I can help.")])
    svc = shop.world.make_service(model)
    _send(svc, "please call me back tomorrow about my parcel")
    assert model.calls == 1
    assert _escalations(shop) == []
    assert shop.world.scalar("SELECT status FROM conversations") == "open"


def test_model_may_escalate_through_the_tool(shop: Shop) -> None:
    model = FakeModel(
        [Call("escalate_to_human", {"reason": "agent_decision"}), Say("A human will help.")]
    )
    svc = shop.world.make_service(model)
    _send(svc, "my order is a strange situation, hard to explain")
    assert _escalations(shop) == [("agent_decision", "open")]
    assert shop.world.scalar("SELECT status FROM conversations") == "escalated"


def test_repeated_verification_failure_escalates(shop: Shop) -> None:
    world = shop.world
    steps: list[Any] = []
    for i in range(1, 4):
        steps += [
            Call(
                "verify_customer",
                {"order_number": world.order_number, "email_or_phone": f"[EMAIL_{i}]"},
            ),
            Say("could not verify"),
        ]
    model = FakeModel(steps)
    svc = world.make_service(model)
    for i in range(1, 4):
        _send(svc, f"order {world.order_number} email wrong{i}@example.com")
    assert world.scalar("SELECT failed_verifications FROM conversations") == 3
    assert _escalations(shop) == [("repeated_failure", "open")]
    assert world.scalar("SELECT status FROM conversations") == "escalated"
    calls = model.calls
    _send(svc, "one more try")
    assert model.calls == calls


def test_agent_can_request_a_cancellation_end_to_end(shop: Shop) -> None:
    world = shop.world
    model = FakeModel(
        [
            Call(
                "verify_customer",
                {"order_number": world.order_number, "email_or_phone": "[EMAIL_1]"},
            ),
            Say("verified"),
            Call("request_cancellation", {"order_number": world.order_number, "reason": "oops"}),
            Say("I have asked a human to review it; it is pending."),
        ]
    )
    svc = world.make_service(model)
    _send(svc, f"order {world.order_number}, email {world.email}")
    reply = _send(svc, "please cancel it, ordered by mistake")
    assert "pending" in reply.lower()
    assert [tuple(r) for r in world.rows("SELECT kind, status FROM approval_requests")] == [
        ("cancellation", "pending")
    ]
    assert shop.order_status(world.order_number) == "shipped"
