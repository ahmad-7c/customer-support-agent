"""`/admin`: the human side of the support desk (M6, agent-safety rules 1 and 6).

Every JSON route needs the `X-Admin-Token` header (`require_admin`). The admin page itself
(`/admin/ui` and its script and stylesheet) is public static content with no data and no secret:
it asks staff for the token, keeps it in `sessionStorage` only and sends it as `X-Admin-Token`.
A strict Content-Security-Policy (no inline script, no eval, no framing) means injected text in
a transcript can never run as code in a staff member's browser.
"""

import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from support_agent.api.deps import get_db_session, get_notifier, require_admin
from support_agent.approvals.service import (
    ApprovalNotFound,
    ApprovalOut,
    ApprovalService,
    ApprovalStateError,
)
from support_agent.conversations.desk import (
    ConversationNotFound,
    EscalationOut,
    HumanDesk,
    MessageOut,
    TranscriptOut,
)
from support_agent.conversations.notifier import Notifier

STATIC_DIR = Path(__file__).parent / "static" / "admin"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _no_store(response: Response) -> None:
    """Admin JSON holds raw customer PII: no browser or proxy may keep a copy."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin), Depends(_no_store)]
)
ui_router = APIRouter(prefix="/admin/ui", tags=["admin"], include_in_schema=False)

DbSession = Annotated[Session, Depends(get_db_session)]
StaffName = Annotated[str, Field(min_length=1, max_length=64)]
ApprovalStatus = Literal["pending", "executed", "rejected", "failed"]
EscalationStatus = Literal["open", "resolved"]


class ApproveIn(BaseModel):
    decided_by: StaffName


class RejectIn(BaseModel):
    decided_by: StaffName
    note: Annotated[str, Field(min_length=1, max_length=1000)]


class ReplyIn(BaseModel):
    author: StaffName
    text: Annotated[str, Field(min_length=1, max_length=4000)]


def _approvals(db: Session) -> ApprovalService:
    return ApprovalService(lambda: db)


def _desk(db: Session, notifier: Notifier | None = None) -> HumanDesk:
    return HumanDesk(lambda: db, notifier)


# --- approvals ---------------------------------------------------------------------------------


@router.get("/approvals")
def list_approvals(
    db: DbSession, status: Annotated[ApprovalStatus | None, Query()] = "pending"
) -> list[ApprovalOut]:
    return _approvals(db).list(status)


@router.post("/approvals/{request_id}/approve")
def approve(request_id: uuid.UUID, body: ApproveIn, db: DbSession) -> ApprovalOut:
    """Execute the request. 200 with status `executed`, or `failed` if the store refused."""
    try:
        return _approvals(db).approve(request_id, body.decided_by)
    except ApprovalNotFound:
        raise HTTPException(status_code=404, detail="Request not found") from None
    except ApprovalStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post("/approvals/{request_id}/reject")
def reject(request_id: uuid.UUID, body: RejectIn, db: DbSession) -> ApprovalOut:
    try:
        return _approvals(db).reject(request_id, body.decided_by, body.note)
    except ApprovalNotFound:
        raise HTTPException(status_code=404, detail="Request not found") from None
    except ApprovalStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


# --- escalations and conversations -------------------------------------------------------------


@router.get("/escalations")
def list_escalations(
    db: DbSession, status: Annotated[EscalationStatus | None, Query()] = "open"
) -> list[EscalationOut]:
    return _desk(db).escalations(status)


@router.get("/conversations/{conversation_id}")
def transcript(conversation_id: uuid.UUID, db: DbSession) -> TranscriptOut:
    try:
        return _desk(db).transcript(conversation_id)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found") from None


@router.post("/conversations/{conversation_id}/reply", status_code=201)
def human_reply(
    conversation_id: uuid.UUID,
    body: ReplyIn,
    db: DbSession,
    notifier: Annotated[Notifier, Depends(get_notifier)],
) -> MessageOut:
    try:
        return _desk(db, notifier).reply(conversation_id, body.author, body.text)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found") from None


@router.post("/conversations/{conversation_id}/resolve")
def resolve(conversation_id: uuid.UUID, db: DbSession) -> TranscriptOut:
    try:
        return _desk(db).resolve(conversation_id)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found") from None


# --- the admin page (static, public, holds no data) --------------------------------------------


def _static(name: str, media_type: str) -> FileResponse:
    return FileResponse(STATIC_DIR / name, media_type=media_type, headers=SECURITY_HEADERS)


@ui_router.get("")
def admin_page() -> FileResponse:
    return _static("admin.html", "text/html; charset=utf-8")


@ui_router.get("/admin.js")
def admin_script() -> FileResponse:
    return _static("admin.js", "text/javascript; charset=utf-8")


@ui_router.get("/admin.css")
def admin_styles() -> FileResponse:
    return _static("admin.css", "text/css; charset=utf-8")
