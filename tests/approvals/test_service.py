"""ApprovalService: the only code path that executes an action (agent-safety rule 1)."""

import threading
from typing import Any

import pytest

from tests.approvals.conftest import Shop

pytestmark = pytest.mark.integration

ADMIN = "alice"


def _svc(shop: Shop) -> Any:
    from support_agent.approvals.service import ApprovalService

    return ApprovalService(shop.factory)


def test_list_filters_by_status(shop: Shop) -> None:
    conv = shop.conversation()
    a, b = shop.order(), shop.order()
    first = shop.pending(conv, a, "cancellation")
    second = shop.pending(conv, b, "cancellation")
    svc = _svc(shop)
    svc.reject(second, ADMIN, "no")
    assert {str(r.id) for r in svc.list("pending")} == {first}
    assert {str(r.id) for r in svc.list("rejected")} == {second}
    assert {str(r.id) for r in svc.list(None)} == {first, second}


def test_approve_cancellation_executes_it(shop: Shop) -> None:
    order, conv = shop.order(status="paid"), shop.conversation()
    request_id = shop.pending(conv, order, "cancellation")
    _svc(shop).approve(request_id, ADMIN)
    assert shop.order_status(order) == "cancelled"
    row = shop.request_row(request_id)
    assert (row.status, row.decided_by, row.error) == ("executed", ADMIN, None)
    assert row.decided_at is not None


def test_approve_refund_executes_it(shop: Shop) -> None:
    order, conv = shop.order(status="delivered"), shop.conversation()
    request_id = shop.pending(conv, order, "refund", amount_cents=1000, reason="damaged")
    _svc(shop).approve(request_id, ADMIN)
    assert shop.refunds(order) == 1
    assert shop.request_row(request_id).status == "executed"


def test_approve_address_change_executes_it(shop: Shop) -> None:
    order, conv = shop.order(status="paid"), shop.conversation()
    sql = "SELECT shipping_address_id::text FROM orders WHERE order_number = :n"
    before = shop.world.scalar(sql, n=order)
    request_id = shop.pending(
        conv, order, "address_change", new_address="12 Oak Lane, Leeds, LS1 4AB, GB"
    )
    _svc(shop).approve(request_id, ADMIN)
    assert shop.world.scalar(sql, n=order) != before
    assert shop.request_row(request_id).status == "executed"


def test_approving_twice_never_executes_twice(shop: Shop) -> None:
    from support_agent.approvals.service import ApprovalStateError

    order, conv = shop.order(status="delivered"), shop.conversation()
    request_id = shop.pending(conv, order, "refund", amount_cents=1000, reason="damaged")
    svc = _svc(shop)
    svc.approve(request_id, ADMIN)
    with pytest.raises(ApprovalStateError):
        svc.approve(request_id, ADMIN)
    assert shop.refunds(order) == 1


def test_two_simultaneous_approvals_execute_exactly_once(shop: Shop) -> None:
    from support_agent.approvals.service import ApprovalStateError

    order, conv = shop.order(status="delivered"), shop.conversation()
    request_id = shop.pending(conv, order, "refund", amount_cents=1000, reason="damaged")
    svc = _svc(shop)
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        barrier.wait()
        try:
            svc.approve(request_id, ADMIN)
            outcomes.append("ok")
        except ApprovalStateError:
            outcomes.append("state")

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["ok", "state"]
    assert shop.refunds(order) == 1


def test_reject_leaves_the_store_unchanged(shop: Shop) -> None:
    order, conv = shop.order(status="paid"), shop.conversation()
    request_id = shop.pending(conv, order, "cancellation")
    _svc(shop).reject(request_id, ADMIN, "outside policy")
    assert shop.order_status(order) == "paid"
    row = shop.request_row(request_id)
    assert (row.status, row.decided_by, row.decision_note) == ("rejected", ADMIN, "outside policy")
    assert row.decided_at is not None


def test_a_decided_request_cannot_be_decided_again(shop: Shop) -> None:
    from support_agent.approvals.service import ApprovalStateError

    order, conv = shop.order(status="paid"), shop.conversation()
    request_id = shop.pending(conv, order, "cancellation")
    svc = _svc(shop)
    svc.reject(request_id, ADMIN, "no")
    with pytest.raises(ApprovalStateError):
        svc.approve(request_id, ADMIN)
    with pytest.raises(ApprovalStateError):
        svc.reject(request_id, ADMIN, "again")
    assert shop.order_status(order) == "paid"


def test_action_not_allowed_marks_the_request_failed_and_store_unchanged(shop: Shop) -> None:
    from support_agent.approvals.service import ApprovalStateError

    order, conv = shop.order(status="shipped"), shop.conversation()
    request_id = shop.pending(conv, order, "cancellation")
    svc = _svc(shop)
    svc.approve(request_id, ADMIN)  # no exception: the failure is recorded, not raised
    row = shop.request_row(request_id)
    assert row.status == "failed"
    assert "shipped" in row.error
    assert shop.order_status(order) == "shipped"
    with pytest.raises(ApprovalStateError):
        svc.approve(request_id, ADMIN)  # a failed request is final


def test_refund_above_what_is_left_fails_cleanly(shop: Shop) -> None:
    order, conv = shop.order(status="delivered", total_cents=5500), shop.conversation()
    request_id = shop.pending(conv, order, "refund", amount_cents=999_999, reason="x")
    _svc(shop).approve(request_id, ADMIN)
    assert shop.request_row(request_id).status == "failed"
    assert shop.refunds(order) == 0
    assert shop.order_status(order) == "delivered"


def test_unknown_request_id(shop: Shop) -> None:
    from support_agent.approvals.service import ApprovalNotFound

    svc = _svc(shop)
    missing = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(ApprovalNotFound):
        svc.approve(missing, ADMIN)
    with pytest.raises(ApprovalNotFound):
        svc.reject(missing, ADMIN, "x")


def _shipping_address(shop: Shop, order: str) -> str:
    row = shop.world.rows(
        "SELECT a.line1, a.line2, a.city, a.region, a.postal_code, a.country FROM orders o"
        " JOIN addresses a ON a.id = o.shipping_address_id WHERE o.order_number = :n",
        n=order,
    )[0]
    return ", ".join(part for part in row if part)


def test_address_change_executes_every_part_the_admin_saw(shop: Shop) -> None:
    """The admin approves the address text shown; no part of it may be dropped or reordered."""
    order, conv = shop.order(status="paid"), shop.conversation()
    shown = "12 Oak Lane, Flat 3, Headingley, Leeds, LS1 4AB, GB"
    request_id = shop.pending(conv, order, "address_change", new_address=shown)
    _svc(shop).approve(request_id, ADMIN)
    assert shop.request_row(request_id).status == "executed"
    assert _shipping_address(shop, order) == shown


def test_address_too_long_for_the_store_fails_cleanly(shop: Shop) -> None:
    order, conv = shop.order(status="paid"), shop.conversation()
    request_id = shop.pending(
        conv, order, "address_change", new_address="x" * 300 + ", Leeds, LS1 4AB, GB"
    )
    result = _svc(shop).approve(request_id, ADMIN)
    assert result.status == "failed"
    assert shop.request_row(request_id).status == "failed"
