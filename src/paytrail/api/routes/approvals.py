from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from paytrail.db.models import Message, Trip
from paytrail.db.session import session_scope
from paytrail.knowledge import get_knowledge
from paytrail.orchestrator.jobs import dispatch
from paytrail.outbox import outbox
from paytrail.read.sie_client import get_gateway

router = APIRouter(tags=["approvals"])


class Decision(BaseModel):
    by: str = "owner"
    note: str = ""
    edited_template: str | None = None


def _msg(m: Message, s=None) -> dict:
    extra = {"purpose": get_knowledge().labels["loops"].get(m.loop, m.loop)}
    if s is not None and m.trip_id:
        t = s.get(Trip, m.trip_id)
        extra.update(trip=t.code, lr_no=t.lr_no, route=t.route)
    return {**extra,"id": m.id, "audience": m.audience, "to": m.to, "language": m.language, "loop": m.loop, "state": m.state,
            "text": m.text, "gloss_en": m.gloss_en, "template": m.template, "problems": m.problems,
            "attachments": m.attachments, "tailoring": (m.facts or {}).get("_tailoring", []), "max_amount": m.max_amount,
            "evidence_opened": m.evidence_opened, "guard_warning": m.guard_warning, "guard_warning_ack": m.guard_warning_ack,
            "trip_id": m.trip_id, "case_id": m.case_id, "created_at": m.created_at, "sent_at": m.sent_at}


@router.get("/messages")
def list_messages(state: str | None = None) -> list[dict]:
    with session_scope() as s:
        q = select(Message).where(Message.direction == "out").order_by(Message.id.desc())
        if state:
            q = q.where(Message.state == state)
        return [_msg(m, s) for m in s.scalars(q).all()]


@router.post("/messages/{message_id}/open-evidence")
def open_evidence(message_id: int) -> dict:
    with session_scope() as s:
        return _msg(outbox.open_evidence(s, message_id))


@router.post("/messages/{message_id}/acknowledge-warning")
def acknowledge_warning(message_id: int, decision: Decision) -> dict:
    with session_scope() as s:
        try:
            return _msg(outbox.acknowledge_warning(s, message_id, decision.by))
        except outbox.ApprovalRefused as error:
            raise HTTPException(404, str(error)) from error


@router.post("/messages/{message_id}/approve")
def approve(message_id: int, decision: Decision) -> dict:
    with session_scope() as s:
        try:
            return _msg(outbox.approve(s, message_id, decision.by, get_knowledge(), get_gateway(), decision.edited_template))
        except outbox.ApprovalRefused as error:
            raise HTTPException(409, str(error)) from error


@router.post("/messages/{message_id}/reject")
def reject(message_id: int, decision: Decision) -> dict:
    with session_scope() as s:
        try:
            result = _msg(outbox.reject(s, message_id, decision.by, decision.note or "rejected"))
        except outbox.ApprovalRefused as error:
            raise HTTPException(409, str(error)) from error
    dispatch("redraft", {"message_id": message_id}, key=f"redraft:{message_id}:{decision.note[:20]}")
    return result
