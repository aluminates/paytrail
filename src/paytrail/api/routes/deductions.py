from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from paytrail.api.routes.workspace import deduction_sentence, review_text, tag_label
from paytrail.db.models import Case, CheckResult, ComplianceDoc, Deduction, Message, ReviewItem, Shipper, Trip
from paytrail.db.session import session_scope
from paytrail.knowledge import get_knowledge
from paytrail.verify import draft_check

router = APIRouter(tags=["deductions"])


def _reply_line(s, d: Deduction, k) -> tuple[str | None, str | None]:
    """The line of the payer reply that covers this deduction, rendered (and that reply's state)."""
    placeholder = f"{{{{fact:{d.line_ref}.contest_amount}}}}"
    q = select(Message).where(Message.loop == "deduction", Message.trip_id == d.trip_id).order_by(Message.id.desc())
    for m in s.scalars(q).all():
        for line in m.template.splitlines():
            if placeholder in line:
                facts = {key: v for key, v in (m.facts or {}).items() if not key.startswith("_")}
                return draft_check.render(line, facts, k), m.state
    return None, None


@router.get("/deductions")
def list_deductions() -> list[dict]:
    k = get_knowledge()
    with session_scope() as s:
        out = []
        for d in s.scalars(select(Deduction).order_by(Deduction.id)).all():
            reply, reply_state = _reply_line(s, d, k)
            checks = s.scalars(select(CheckResult).where(CheckResult.subject == f"deduction:{d.id}")).all()
            out.append({"id": d.id, "trip_id": d.trip_id, "bill_id": d.bill_id, "line_ref": d.line_ref, "reason": d.reason_text, "amount": d.amount,
                        "tag": d.tag, "confidence": d.tag_confidence, "allowed": d.allowed, "verdict": d.verdict,
                        "contest_amount": d.contest_amount, "rule_ids": d.rule_ids,
                        "family": k.tag(d.tag).get("family") if d.tag else None, "reply_line": reply,
                        "reply_state": reply_state, "label": tag_label(d.tag), "sentence": deduction_sentence(d),
                        "family_label": k.labels["families"].get(k.tag(d.tag).get("family") if d.tag else "unclassified", ""),
                        "trip": s.get(Trip, d.trip_id).code if d.trip_id else None,
                        "lr_no": s.get(Trip, d.trip_id).lr_no if d.trip_id else None,
                        "checks": [{"rule_id": c.rule_id, "outcome": c.outcome, "detail": c.detail} for c in checks]})
        return out


def _claim(**target) -> dict:
    from paytrail.orchestrator.workflows import claim_interest

    message_id = claim_interest(**target)
    if message_id is None:
        raise HTTPException(409, "no s.16 interest is claimable here (see the review queue)")
    return {"message_id": message_id}


@router.post("/cases/{case_id}/claim-interest")
def claim_interest_for_case(case_id: int) -> dict:
    """Owner action: draft an s.16 interest notice (any amount; it still waits for approval)."""
    return _claim(case_id=case_id)


@router.post("/bills/{bill_id}/claim-interest")
def claim_interest_for_bill(bill_id: int) -> dict:
    return _claim(bill_id=bill_id)


@router.get("/cases")
def list_cases() -> list[dict]:
    with session_scope() as s:
        out = []
        for c in s.scalars(select(Case).order_by(Case.id)).all():
            closing = next((h for h in reversed(c.history or []) if h.get("event", "").startswith("closed")), None)
            trip = s.get(Trip, c.trip_id) if c.trip_id else None
            out.append({"id": c.id, "trip_id": c.trip_id, "stage": c.stage, "status": c.status, "amount": c.amount,
                        "closing": closing, "history": c.history, "trip": trip.code if trip else None,
                        "lr_no": trip.lr_no if trip else None, "shipper": s.get(Shipper, c.shipper_id).name,
                        "stage_label": get_knowledge().labels["case_stages"].get(c.stage, c.stage),
                        "lines": [deduction_sentence(d) for d in (s.get(Deduction, i) for i in c.deduction_ids or []) if d]})
        return out


class CloseCase(BaseModel):
    status: str  # paid | waived
    note: str = ""


@router.post("/cases/{case_id}/close")
def close(case_id: int, body: CloseCase) -> dict:
    """The owner closes a case (e.g. MSMED interest paid or waived). Pending drafts are superseded."""
    from paytrail.relationship.cases import close_case

    if body.status not in ("paid", "waived"):
        raise HTTPException(422, "status must be paid or waived")
    with session_scope() as s:
        case = s.get(Case, case_id)
        if case is None:
            raise HTTPException(404)
        if case.status != "open":
            raise HTTPException(409, f"case is already {case.status}")
        close_case(s, case, body.status, {"event": f"closed by owner: {body.status}", "note": body.note[:300]},
                   f"case {case.id} closed by the owner ({body.status})")
        return {"id": case.id, "status": case.status}


@router.get("/reviews")
def list_reviews() -> list[dict]:
    with session_scope() as s:
        return [{"id": r.id, "subject": r.subject, "reason": r.reason, "detail": r.detail, "trip_id": r.trip_id,
                 "status": r.status, "text": review_text(r)} for r in s.scalars(select(ReviewItem).order_by(ReviewItem.id.desc())).all()]


@router.get("/form168")
def form168_reconciliation() -> dict:
    """The latest Form 168 upload and its reconciliation per payer and quarter."""
    with session_scope() as s:
        doc = s.scalars(select(ComplianceDoc).where(ComplianceDoc.kind == "form_168").order_by(ComplianceDoc.id.desc())).first()
        if doc is None:
            return {"uploaded": None, "rows": []}
        return {"uploaded": doc.signed_date, "tax_year": doc.tax_year, "evidence_id": doc.evidence_id,
                "rows": (doc.data or {}).get("reconciliation", [])}
