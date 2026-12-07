from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select

from paytrail.billing.bill import contract_for
from paytrail.billing.render import bill_html
from paytrail.db.models import Bill, Evidence, Message, Operator, Shipper, Trip
from paytrail.db.session import session_scope
from paytrail.knowledge import get_knowledge

router = APIRouter(tags=["bills"])


def _bill(b: Bill, s=None) -> dict:
    extra = {}
    if s is not None:
        trip = s.get(Trip, b.trip_id)
        msg = s.scalars(select(Message).where(Message.trip_id == b.trip_id, Message.loop == "bill")
                        .order_by(Message.id.desc())).first()
        extra = {"trip": trip.code, "lr_no": trip.lr_no, "shipper": s.get(Shipper, trip.shipper_id).name,
                 "message_state": msg.state if msg else None, "message_id": msg.id if msg else None,
                 "attachments": [{"id": e.id, "label": get_knowledge().labels["documents"].get((e.data or {}).get("role"),
                                                                                         (e.data or {}).get("role")),
                                  "media_url": f"/api/media/{e.media_sha256}" if e.media_sha256 else None}
                                 for e in (s.get(Evidence, a) for a in (msg.attachments if msg else [])) if e],
                 "reasons": (msg.facts or {}).get("_tailoring", []) if msg else []}
    return {**extra,"id": b.id, "bill_no": b.bill_no, "trip_id": b.trip_id, "date": b.bill_date, "tax_mode": b.tax_mode,
            "subtotal": b.subtotal, "gst": b.gst, "total": b.total, "status": b.status, "hold_reason": b.hold_reason,
            "place_of_supply": b.place_of_supply, "gstr1_reported": b.gstr1_reported,
            "lines": [{"kind": line.kind, "tax_head": line.tax_head, "description": line.description, "amount": line.amount,
                       "evidence_ids": line.evidence_ids, "flags": line.flags} for line in b.lines]}


@router.get("/bills")
def list_bills() -> list[dict]:
    with session_scope() as s:
        return [_bill(b, s) for b in s.scalars(select(Bill).order_by(Bill.id)).all()]


class Gstr1(BaseModel):
    reported: bool = True


@router.post("/bills/{bill_id}/gstr1")
def set_gstr1(bill_id: int, body: Gstr1) -> dict:
    """The clerk marks a forward-charge invoice as reported (or not) in GSTR-1."""
    with session_scope() as s:
        b = s.get(Bill, bill_id)
        if b is None:
            raise HTTPException(404)
        b.gstr1_reported = body.reported
        return _bill(b)


@router.get("/bills/{bill_id}/html", response_class=HTMLResponse)
def bill_page(bill_id: int) -> str:
    with session_scope() as s:
        b = s.get(Bill, bill_id)
        if b is None:
            raise HTTPException(404)
        trip = s.get(Trip, b.trip_id)
        contract = contract_for(s, trip)
        return bill_html({"bill": b, "trip": trip, "operator": s.get(Operator, trip.operator_id),
                          "shipper": s.get(Shipper, trip.shipper_id), "credit_days": contract.credit_days if contract else 45})
