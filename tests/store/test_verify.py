"""verify_customer: fail closed, normalised, never raises, never hints."""

from typing import Any

import pytest

from tests.db.helpers import make_customer, make_order_graph

pytestmark = pytest.mark.integration


def _setup(session: Any) -> tuple[Any, Any, Any]:
    from support_agent.store.service import StoreService

    customer = make_customer(email="jane.doe@example.com", phone="+1 (555) 123-4567")
    from tests.db.helpers import make_address, make_order

    address = make_address(customer)
    order = make_order(customer, address)
    session.add_all([customer, address, order])
    session.flush()
    return StoreService(session), customer, order


def test_correct_email_verifies(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, email="jane.doe@example.com") is True


def test_email_is_case_and_whitespace_insensitive(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, email="  Jane.Doe@Example.COM ") is True


def test_correct_phone_verifies_with_formatting(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, phone="+1 555-123-4567") is True
    assert svc.verify_customer(order.order_number, phone="5551234567") is True


def test_wrong_email_fails(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, email="other@example.com") is False


def test_wrong_phone_fails(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, phone="+1 555 000 0000") is False


def test_unknown_order_returns_false_not_raise(session: Any) -> None:
    svc, _, _ = _setup(session)
    assert svc.verify_customer("ORD-999999", email="jane.doe@example.com") is False


def test_no_credentials_fails(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number) is False
    assert svc.verify_customer(order.order_number, email=None, phone=None) is False


def test_empty_strings_fail(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, email="", phone="") is False


def test_short_phone_fragment_does_not_verify(session: Any) -> None:
    svc, _, order = _setup(session)
    assert svc.verify_customer(order.order_number, phone="4567") is False


def test_malformed_order_number_returns_false(session: Any) -> None:
    svc, _, _ = _setup(session)
    assert svc.verify_customer("' OR 1=1 --", email="jane.doe@example.com") is False


def test_other_customers_email_does_not_verify(session: Any) -> None:
    svc, _, order = _setup(session)
    other, _, _, _ = make_order_graph(session)
    assert svc.verify_customer(order.order_number, email=other.email) is False


def test_failure_log_has_no_credentials(session: Any, caplog: pytest.LogCaptureFixture) -> None:
    svc, _, order = _setup(session)
    with caplog.at_level("INFO", logger="support_agent.store.service"):
        svc.verify_customer(order.order_number, email="leak.me@example.com", phone="5550001111")
        svc.verify_customer("ORD-999998", email="leak.me@example.com")
    assert "leak.me" not in caplog.text
    assert "5550001111" not in caplog.text
    # unknown order and wrong credentials log the same message (no enumeration via logs)
    assert len([r for r in caplog.records if r.getMessage().startswith("verification failed")]) == 2
