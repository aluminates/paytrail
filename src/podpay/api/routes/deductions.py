from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from podpay.db.models import Case, CheckResult, Deduction, ReviewItem
from podpay.db.session import session_scope

router = APIRouter(tags=["deductions"])


@router.get("/deductions")
def list_deductions() -> list[dict]:
    with session_scope() as s:
        out = []
        for d in s.scalars(select(Deduction).order_by(Deduction.id)).all():
            checks = s.scalars(select(CheckResult).where(CheckResult.subject == f"deduction:{d.id}")).all()
            out.append({"id": d.id, "trip_id": d.trip_id, "line_ref": d.line_ref, "reason": d.reason_text, "amount": d.amount,
                        "tag": d.tag, "confidence": d.tag_confidence, "allowed": d.allowed, "verdict": d.verdict,
                        "contest_amount": d.contest_amount, "rule_ids": d.rule_ids,
                        "checks": [{"rule_id": c.rule_id, "outcome": c.outcome, "detail": c.detail} for c in checks]})
        return out


@router.get("/cases")
def list_cases() -> list[dict]:
    with session_scope() as s:
        return [{"id": c.id, "trip_id": c.trip_id, "stage": c.stage, "status": c.status, "amount": c.amount,
                 "history": c.history} for c in s.scalars(select(Case).order_by(Case.id)).all()]


@router.get("/reviews")
def list_reviews() -> list[dict]:
    with session_scope() as s:
        return [{"id": r.id, "subject": r.subject, "reason": r.reason, "detail": r.detail, "trip_id": r.trip_id,
                 "status": r.status} for r in s.scalars(select(ReviewItem).order_by(ReviewItem.id.desc())).all()]
