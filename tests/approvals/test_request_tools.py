"""Action tools only ever INSERT a pending approval_request (agent-safety rules 1 and 2)."""

import pytest

from tests.approvals.conftest import Shop

pytestmark = pytest.mark.integration


def _pending_rows(shop: Shop) -> list[tuple[str, str, str]]:
    return [
        (str(r[0]), r[1], r[2])
        for r in shop.world.rows("SELECT id, kind, status FROM approval_requests ORDER BY kind")
    ]


def test_refund_request_is_pending_and_store_is_untouched(shop: Shop) -> None:
    from support_agent.agent.tools import request_refund_impl

    order, conv = shop.order(status="delivered"), shop.conversation()
    reply = request_refund_impl(shop.ctx(conv, (order,)), order, 1000, "arrived damaged")
    rows = _pending_rows(shop)
    assert [(r[1], r[2]) for r in rows] == [("refund", "pending")]
    assert "pending" in reply.lower()
    assert rows[0][0][:8] in reply.lower()  # a short reference for the customer
    assert shop.refunds(order) == 0
    assert shop.order_status(order) == "delivered"
    row = shop.request_row(rows[0][0])
    assert row.payload["amount_cents"] == 1000


def test_refund_without_amount_means_everything_still_refundable(shop: Shop) -> None:
    from support_agent.agent.tools import request_refund_impl

    order, conv = shop.order(status="delivered", total_cents=5500), shop.conversation()
    request_refund_impl(shop.ctx(conv, (order,)), order, None, "changed my mind")
    request_id = _pending_rows(shop)[0][0]
    assert shop.request_row(request_id).payload["amount_cents"] == 5500


def test_cancellation_request_is_pending_and_order_unchanged(shop: Shop) -> None:
    from support_agent.agent.tools import request_cancellation_impl

    order, conv = shop.order(status="paid"), shop.conversation()
    reply = request_cancellation_impl(shop.ctx(conv, (order,)), order, "ordered by mistake")
    assert [(r[1], r[2]) for r in _pending_rows(shop)] == [("cancellation", "pending")]
    assert "pending" in reply.lower()
    assert shop.order_status(order) == "paid"


def test_request_is_linked_to_the_conversation_and_order(shop: Shop) -> None:
    from support_agent.agent.tools import request_cancellation_impl

    order, conv = shop.order(), shop.conversation()
    request_cancellation_impl(shop.ctx(conv, (order,)), order, "mistake")
    assert shop.world.scalar("SELECT conversation_id::text FROM approval_requests") == conv
    assert (
        shop.world.scalar(
            "SELECT o.order_number FROM approval_requests a JOIN orders o ON o.id = a.order_id"
        )
        == order
    )
    assert shop.world.scalar("SELECT customer_reason FROM approval_requests") == "mistake"


def test_address_change_resolves_the_placeholder_on_the_server(shop: Shop) -> None:
    from support_agent.agent.tools import request_address_change_impl

    order, conv = shop.order(status="paid"), shop.conversation()
    ctx = shop.ctx(conv, (order,))
    masked = ctx.vault.mask("please ship to: 12 Oak Lane, Leeds, LS1 4AB, GB")
    assert "[ADDRESS_1]" in masked
    placeholder = "[ADDRESS_1]"
    reply = request_address_change_impl(ctx, order, placeholder)
    assert "12 Oak Lane" not in reply  # the model never gets the raw address back
    assert [(r[1], r[2]) for r in _pending_rows(shop)] == [("address_change", "pending")]
    stored = str(shop.request_row(_pending_rows(shop)[0][0]).payload)
    assert "Oak Lane" in stored and "[ADDRESS_1]" not in stored


def test_address_change_with_unknown_placeholder_or_raw_text_is_refused(shop: Shop) -> None:
    from support_agent.agent.tools import request_address_change_impl

    order, conv = shop.order(), shop.conversation()
    ctx = shop.ctx(conv, (order,))
    request_address_change_impl(ctx, order, "[ADDRESS_9]")
    request_address_change_impl(ctx, order, "somewhere else entirely")
    assert shop.count("approval_requests") == 0


@pytest.mark.parametrize("tool", ["refund", "cancellation", "address"])
def test_unverified_order_is_refused_and_nothing_is_created(shop: Shop, tool: str) -> None:
    from support_agent.agent import tools
    from support_agent.agent.tools import VERIFICATION_REQUIRED

    order, conv = shop.order(), shop.conversation()
    ctx = shop.ctx(conv, verified=())
    if tool == "refund":
        reply = tools.request_refund_impl(ctx, order, 100, "x")
    elif tool == "cancellation":
        reply = tools.request_cancellation_impl(ctx, order, "x")
    else:
        reply = tools.request_address_change_impl(ctx, order, "[ADDRESS_1]")
    assert reply == VERIFICATION_REQUIRED
    assert shop.count("approval_requests") == 0


def test_verifying_one_order_does_not_unlock_another(shop: Shop) -> None:
    from support_agent.agent.tools import VERIFICATION_REQUIRED, request_cancellation_impl

    mine, other, conv = shop.order(), shop.order(), shop.conversation()
    reply = request_cancellation_impl(shop.ctx(conv, (mine,)), other, "x")
    assert reply == VERIFICATION_REQUIRED
    assert shop.count("approval_requests") == 0


def test_duplicate_pending_request_returns_the_existing_reference(shop: Shop) -> None:
    from support_agent.agent.tools import request_cancellation_impl

    order, conv = shop.order(), shop.conversation()
    ctx = shop.ctx(conv, (order,))
    first = request_cancellation_impl(ctx, order, "mistake")
    second = request_cancellation_impl(ctx, order, "mistake again")
    assert shop.count("approval_requests") == 1
    request_id = _pending_rows(shop)[0][0]
    assert request_id[:8] in first.lower() and request_id[:8] in second.lower()


def test_tools_never_call_the_store_actions(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    from support_agent.agent.tools import request_cancellation_impl, request_refund_impl
    from support_agent.store import actions

    def boom(*args: object, **kw: object) -> None:
        raise AssertionError("the agent must have no code path to execute an action")

    for name in ("cancel_order", "issue_refund", "change_shipping_address"):
        monkeypatch.setattr(actions, name, boom)
    order, conv = shop.order(status="delivered"), shop.conversation()
    ctx = shop.ctx(conv, (order,))
    request_refund_impl(ctx, order, 100, "x")
    request_cancellation_impl(ctx, order, "x")


def test_escalate_tool_escalates_the_conversation(shop: Shop) -> None:
    from support_agent.agent.tools import escalate_to_human_impl

    conv = shop.conversation()
    reply = escalate_to_human_impl(shop.ctx(conv), "legal_safety")
    assert "human" in reply.lower()
    assert (
        shop.world.scalar("SELECT status FROM conversations WHERE id = :i", i=conv) == "escalated"
    )
    assert shop.world.rows("SELECT reason, status FROM escalations") == [("legal_safety", "open")]


def test_escalate_tool_maps_free_text_to_agent_decision_and_is_idempotent(shop: Shop) -> None:
    from support_agent.agent.tools import escalate_to_human_impl

    conv = shop.conversation()
    ctx = shop.ctx(conv)
    escalate_to_human_impl(ctx, "customer seems confused about something")
    escalate_to_human_impl(ctx, "agent_decision")
    assert shop.world.rows("SELECT reason FROM escalations") == [("agent_decision",)]


def test_tools_are_registered_on_the_agent() -> None:
    from support_agent.agent.tools import ALL_TOOLS

    names = {t.name for t in ALL_TOOLS}
    assert {
        "request_refund",
        "request_cancellation",
        "request_address_change",
        "escalate_to_human",
    } <= names


def test_refund_above_what_is_refundable_is_refused_at_request_time(shop: Shop) -> None:
    """The model (or an injected message) cannot queue a refund bigger than the order allows."""
    from support_agent.agent.tools import request_refund_impl

    order, conv = shop.order(status="delivered", total_cents=5500), shop.conversation()
    reply = request_refund_impl(shop.ctx(conv, (order,)), order, 9_999_999, "give me more")
    assert _pending_rows(shop) == []
    assert "no request was created" in reply.lower()
