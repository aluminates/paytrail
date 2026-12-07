"""Per-shipper relationship profile from payment and dispute history."""

from __future__ import annotations

from statistics import mean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db.models import Case, Deduction, Payment, Remittance, Shipper


def profile(session: Session, shipper: Shipper) -> dict[str, Any]:
    payments = session.scalars(select(Payment).where(Payment.shipper_id == shipper.id)).all()
    days = [p.days_to_pay for p in payments if p.days_to_pay is not None]
    deductions = session.scalars(select(Deduction).join(Remittance).where(Remittance.shipper_id == shipper.id)).all()
    cases = session.scalars(select(Case).where(Case.shipper_id == shipper.id)).all()
    waived = [c for c in cases if c.status == "waived"]
    business = sum(p.gross for p in payments)
    return {
        "shipper": shipper.name,
        "industry": shipper.industry,
        "contact": shipper.contact_name,
        "language": shipper.contact_language,
        "payments": len(payments),
        "business_paise": business,
        "avg_days_to_pay": round(mean(days), 1) if days else None,
        "deduction_lines": len(deductions),
        "dispute_rate": round(len(deductions) / len(payments), 2) if payments else None,
        "waivers": len(waived),
        "on_treds": shipper.on_treds,
        "importance": "high" if business > 50_00_000_00 else ("medium" if business > 10_00_000_00 else "low"),
    }
