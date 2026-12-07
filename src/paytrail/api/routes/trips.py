from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from paytrail.db import repositories as repo
from paytrail.db.models import CheckResult, Evidence, ReviewItem, Shipper, Trip, TripEvent
from paytrail.db.session import session_scope
from paytrail.api.routes.workspace import field_sources

router = APIRouter(tags=["trips"])


@router.get("/trips")
def list_trips() -> list[dict]:
    with session_scope() as s:
        out = []
        for t in s.scalars(select(Trip).order_by(Trip.id)).all():
            bill = repo.bill_for_trip(s, t.id)
            out.append({"id": t.id, "code": t.code, "lr_no": t.lr_no, "route": t.route, "state": t.state,
                        "shipper": s.get(Shipper, t.shipper_id).name, "bill_total": bill.total if bill else None,
                        "open_reviews": len(s.scalars(select(ReviewItem).where(ReviewItem.trip_id == t.id,
                                                                               ReviewItem.status == "open")).all())})
        return out


@router.get("/trips/{trip_id}")
def trip_detail(trip_id: int) -> dict:
    with session_scope() as s:
        t = s.get(Trip, trip_id)
        if t is None:
            raise HTTPException(404)
        events = s.scalars(select(TripEvent).where(TripEvent.trip_id == t.id).order_by(TripEvent.ts)).all()
        evidence = s.scalars(select(Evidence).where(Evidence.trip_id == t.id).order_by(Evidence.ts)).all()
        checks = s.scalars(select(CheckResult).where(CheckResult.subject == f"trip:{t.id}").order_by(CheckResult.id)).all()
        reviews = s.scalars(select(ReviewItem).where(ReviewItem.trip_id == t.id)).all()
        return {
            "trip": {"id": t.id, "code": t.code, "lr_no": t.lr_no, "route": t.route, "vehicle_no": t.vehicle_no,
                     "state": t.state, "goods": t.goods, "accepted_on": t.accepted_on, "pod_retakes": t.pod_retakes},
            "timeline": [{"ts": e.ts, "type": e.type, "source": e.source, "evidence_id": e.evidence_id, "data": e.data} for e in events],
            "evidence": [{"id": e.id, "source": e.source, "role": (e.data or {}).get("role"), "ts": e.ts,
                          "quoted_text": e.quoted_text[:400], "media": e.media_sha256} for e in evidence],
            "checks": [{"rule_id": c.rule_id, "outcome": c.outcome, "detail": c.detail} for c in checks],
            "reviews": [{"id": r.id, "reason": r.reason, "detail": r.detail, "status": r.status} for r in reviews],
            "fields": field_sources(s, t.id),  # field -> document_id -> media_url (the source photo)
        }
