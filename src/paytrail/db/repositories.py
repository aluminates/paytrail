"""Small query helpers shared by workflows, tools and the API."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db.models import (
    Bill,
    CheckResult,
    ComplianceDoc,
    Document,
    Driver,
    Evidence,
    ExtractedField,
    Payment,
    ReviewItem,
    Shipper,
    Trip,
    TripEvent,
    Vehicle,
)
from paytrail.domain.models import Check


def latest_doc(session: Session, trip_id: int, doc_type: str) -> tuple[Document | None, dict[str, str]]:
    doc = session.scalars(select(Document).where(Document.trip_id == trip_id, Document.doc_type == doc_type)
                          .order_by(Document.id.desc())).first()
    if doc is None:
        return None, {}
    return doc, doc_fields(session, doc.id)


def doc_fields(session: Session, document_id: int) -> dict[str, str]:
    """Latest value per field; a human correction (reviewed_by set) wins over the model."""
    rows = session.scalars(select(ExtractedField).where(ExtractedField.document_id == document_id)
                           .order_by(ExtractedField.id)).all()
    fields: dict[str, str] = {}
    for row in rows:
        if row.name not in fields or row.reviewed_by:
            fields[row.name] = row.value
    return fields


def events_for(session: Session, trip_id: int) -> list[dict[str, Any]]:
    rows = session.scalars(select(TripEvent).where(TripEvent.trip_id == trip_id).order_by(TripEvent.ts)).all()
    return [{"type": e.type, "ts": e.ts, "source": e.source, "evidence_id": e.evidence_id, "data": e.data} for e in rows]


def evidence_map(session: Session, trip_id: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for ev in session.scalars(select(Evidence).where(Evidence.trip_id == trip_id).order_by(Evidence.id)).all():
        role = (ev.data or {}).get("role")
        if role:
            out[role] = ev.id
    return out


def declaration_for(session: Session, operator_id: int, shipper_id: int, tax_year: str) -> dict[str, Any] | None:
    doc = session.scalars(select(ComplianceDoc).where(
        ComplianceDoc.operator_id == operator_id, ComplianceDoc.shipper_id == shipper_id,
        ComplianceDoc.kind == "s393_4_declaration", ComplianceDoc.tax_year == tax_year)
        .order_by(ComplianceDoc.id.desc())).first()
    if doc is None:
        return None
    return {"tax_year": doc.tax_year, "signed_date": doc.signed_date, "sent_date": doc.sent_date,
            "pan": (doc.data or {}).get("pan"), "vehicle_count": (doc.data or {}).get("vehicle_count"),
            "evidence_id": doc.evidence_id}


def peak_vehicles(session: Session, operator_id: int, year_start: date, year_end: date) -> int:
    """Upper bound of the peak: every vehicle owned at any time in the tax year."""
    rows = session.scalars(select(Vehicle).where(Vehicle.operator_id == operator_id)).all()
    return sum(1 for v in rows if v.owned_from <= year_end and (v.owned_to is None or v.owned_to >= year_start))


def payments_in_year(session: Session, shipper_id: int, year_start: date, year_end: date) -> list[Payment]:
    return list(session.scalars(select(Payment).where(Payment.shipper_id == shipper_id, Payment.paid_on >= year_start,
                                                      Payment.paid_on <= year_end).order_by(Payment.paid_on)).all())


def compliance(session: Session, operator_id: int, kind: str) -> ComplianceDoc | None:
    return session.scalars(select(ComplianceDoc).where(ComplianceDoc.operator_id == operator_id, ComplianceDoc.kind == kind)
                           .order_by(ComplianceDoc.id.desc())).first()


def bill_for_trip(session: Session, trip_id: int) -> Bill | None:
    return session.scalars(select(Bill).where(Bill.trip_id == trip_id).order_by(Bill.id.desc())).first()


def trip_by_lr(session: Session, lr_no: str) -> Trip | None:
    from paytrail.verify.formats import normalize_ref

    target = normalize_ref(lr_no)
    for trip in session.scalars(select(Trip)).all():
        if normalize_ref(trip.lr_no) == target:
            return trip
    return None


def driver_by_phone(session: Session, phone: str) -> Driver | None:
    return session.scalars(select(Driver).where(Driver.phone == phone)).first()


def shipper_by_phone(session: Session, phone: str) -> Shipper | None:
    return session.scalars(select(Shipper).where(Shipper.contact_phone == phone)).first()


def save_checks(session: Session, subject: str, checks: list[Check], version: str) -> None:
    for c in checks:
        session.add(CheckResult(subject=subject, rule_id=c.rule_id, outcome=c.outcome.value, detail=c.detail,
                                value=c.value if isinstance(c.value, (int, float, str, bool, dict, list, type(None))) else str(c.value),
                                knowledge_version=version))


def open_review(session: Session, subject: str, reason: str, detail: str, trip_id: int | None) -> ReviewItem:
    item = ReviewItem(subject=subject, reason=reason, detail=detail, trip_id=trip_id)
    session.add(item)
    return item


def append_history(case, item: dict) -> None:
    """JSON columns are not change-tracked in place: reassign so the update is saved."""
    case.history = [*(case.history or []), item]
