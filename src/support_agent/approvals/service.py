"""`ApprovalService`: the only code path that executes an action (agent-safety rule 1).

A human approves or rejects a `pending` request in the admin page. Approving runs the store
action **in the same transaction** that marks the request `executed`, with the request row
locked (`SELECT ... FOR UPDATE`): two clicks, two tabs or two admins can never execute it twice,
and the request can never say `executed` without the store change (or the other way round).

If the store refuses (`ActionNotAllowed`, e.g. the order shipped in the meantime), the action's
partial work is rolled back to a savepoint and the request is marked `failed` with the reason.
`executed`, `rejected` and `failed` are final.
"""

import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from support_agent.db.models import ApprovalRequest, Order
from support_agent.store import actions
from support_agent.store.errors import ActionNotAllowed, OrderNotFound

logger = logging.getLogger(__name__)

_COUNTRY = re.compile(r"[A-Za-z]{2}")
_MIN_ADDRESS_PARTS = 4  # line1, city, postal code, country
# Column sizes of `addresses` (db/models/customers.py).
_MAX_LINE = 200
_MAX_CITY = 100
_MAX_POSTAL_CODE = 20


class ApprovalNotFound(Exception):  # noqa: N818 - name fixed by the public API
    pass


class ApprovalStateError(Exception):
    """The request is not pending any more (already decided)."""


class ApprovalOut(BaseModel):
    """What the admin page sees of a request (staff may see the real address)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # None for a decided request whose conversation the retention purge removed.
    conversation_id: uuid.UUID | None
    order_number: str
    kind: str
    payload: dict[str, Any]
    customer_reason: str
    status: str
    decided_by: str | None
    decision_note: str | None
    error: str | None
    created_at: datetime
    decided_at: datetime | None


def _parse_address(raw: str) -> dict[str, str | None]:
    """ "line1[, more lines...], city, postal code, country (ISO-2)" -> address fields.

    Every part the admin saw is kept, in order: all the middle parts go into line 2, so
    approving never drops or reorders text of the address shown in the admin page. A part too
    long for the store is refused here, so the request is marked `failed` instead of erroring.
    """
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) < _MIN_ADDRESS_PARTS or not _COUNTRY.fullmatch(parts[-1]):
        raise ActionNotAllowed(
            "address is incomplete: need 'line 1, city, postal code, country code'; "
            "ask the customer for the full address"
        )
    line1, *middle, city, postal_code, country = parts
    line2 = ", ".join(middle) or None
    for name, value, limit in (
        ("line 1", line1, _MAX_LINE),
        ("line 2", line2 or "", _MAX_LINE),
        ("city", city, _MAX_CITY),
        ("postal code", postal_code, _MAX_POSTAL_CODE),
    ):
        if len(value) > limit:
            raise ActionNotAllowed(f"address {name} is longer than {limit} characters")
    return {
        "line1": line1,
        "line2": line2,
        "city": city,
        "postal_code": postal_code,
        "country": country.upper(),
    }


def _execute(db: Session, request: ApprovalRequest, order_number: str) -> None:
    payload = request.payload or {}
    if request.kind == "cancellation":
        actions.cancel_order(db, order_number)
    elif request.kind == "refund":
        amount = payload.get("amount_cents")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise ActionNotAllowed("refund amount is missing")
        reason = str(payload.get("reason") or request.customer_reason or "customer request")
        actions.issue_refund(db, order_number, amount, reason)
    elif request.kind == "address_change":
        fields = _parse_address(str(payload.get("new_address") or ""))
        actions.change_shipping_address(
            db,
            order_number,
            line1=str(fields["line1"]),
            line2=fields["line2"],
            city=str(fields["city"]),
            postal_code=str(fields["postal_code"]),
            country=str(fields["country"]),
        )
    else:  # the CHECK constraint makes this unreachable; fail closed anyway
        raise ActionNotAllowed(f"unknown request kind '{request.kind}'")


class ApprovalService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._factory = session_factory

    def list(self, status: str | None = "pending", limit: int = 200) -> list[ApprovalOut]:
        with self._factory() as db:
            query = (
                select(ApprovalRequest, Order.order_number)
                .join(Order, Order.id == ApprovalRequest.order_id)
                .order_by(ApprovalRequest.created_at, ApprovalRequest.id)
                .limit(limit)
            )
            if status is not None:
                query = query.where(ApprovalRequest.status == status)
            return [self._out(r, n) for r, n in db.execute(query).all()]

    def approve(self, request_id: str | uuid.UUID, decided_by: str) -> ApprovalOut:
        """Execute the request. Returns it as `executed`, or `failed` if the store refused."""
        with self._factory() as db:
            request, order_number = self._locked_pending(db, request_id)
            try:
                with db.begin_nested():
                    _execute(db, request, order_number)
            except (ActionNotAllowed, OrderNotFound) as exc:
                request.status = "failed"
                request.error = str(exc) or type(exc).__name__
                logger.warning("approval %s failed: %s", request.id, type(exc).__name__)
            else:
                request.status = "executed"
                logger.info("approval %s executed (%s)", request.id, request.kind)
            request.decided_by = decided_by
            request.decided_at = db.execute(select(func.now())).scalar_one()
            db.commit()
            return self._out(request, order_number)

    def reject(self, request_id: str | uuid.UUID, decided_by: str, note: str) -> ApprovalOut:
        with self._factory() as db:
            request, order_number = self._locked_pending(db, request_id)
            request.status = "rejected"
            request.decided_by = decided_by
            request.decision_note = note
            request.decided_at = db.execute(select(func.now())).scalar_one()
            db.commit()
            logger.info("approval %s rejected", request.id)
            return self._out(request, order_number)

    # --- helpers ---------------------------------------------------------------------------------

    @staticmethod
    def _locked_pending(db: Session, request_id: str | uuid.UUID) -> tuple[ApprovalRequest, str]:
        try:
            key = request_id if isinstance(request_id, uuid.UUID) else uuid.UUID(str(request_id))
        except ValueError:
            raise ApprovalNotFound(str(request_id)) from None
        # The row lock makes a second, simultaneous approve wait here, then see "executed".
        request = db.scalars(
            select(ApprovalRequest).where(ApprovalRequest.id == key).with_for_update()
        ).one_or_none()
        if request is None:
            raise ApprovalNotFound(str(key))
        if request.status != "pending":
            raise ApprovalStateError(f"request is already {request.status}")
        order_number = db.scalar(select(Order.order_number).where(Order.id == request.order_id))
        return request, str(order_number)

    @staticmethod
    def _out(request: ApprovalRequest, order_number: str) -> ApprovalOut:
        return ApprovalOut(
            id=request.id,
            conversation_id=request.conversation_id,
            order_number=order_number,
            kind=request.kind,
            payload=dict(request.payload or {}),
            customer_reason=request.customer_reason,
            status=request.status,
            decided_by=request.decided_by,
            decision_note=request.decision_note,
            error=request.error,
            created_at=request.created_at,
            decided_at=request.decided_at,
        )
