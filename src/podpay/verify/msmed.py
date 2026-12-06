"""MSMED Act s.15 due date and s.16 interest (3x RBI Bank Rate, monthly rests)."""

from __future__ import annotations

from datetime import date, timedelta

from podpay.domain.money import Paise
from podpay.knowledge import Knowledge


def eligible(udyam_category: str | None, udyam_date: date | None, supply_date: date, k: Knowledge) -> tuple[bool, str]:
    allowed = k.value("msmed.eligibility", "supplier_must_be")
    if not udyam_category or udyam_category not in allowed:
        return False, f"operator is not a Udyam-registered {' or '.join(allowed)} enterprise"
    if udyam_date is None or udyam_date > supply_date:
        return False, "Udyam registration did not exist at the time of supply"
    return True, "Udyam micro/small, registered before supply"


def due_date(accepted_on: date, credit_days: int | None, written_agreement: bool, k: Knowledge) -> date:
    rule = k.rule("msmed.payment_period")
    if not written_agreement or credit_days is None:
        return accepted_on + timedelta(days=int(rule["no_agreement_days"]))
    return accepted_on + timedelta(days=min(int(credit_days), int(rule["max_agreed_days"])))


def bank_rate_on(day: date, k: Knowledge) -> float:
    series = k.value("msmed.interest", "bank_rate_series")
    rate = None
    for effective, value in sorted(series.items()):
        if date.fromisoformat(str(effective)) <= day:
            rate = float(value)
    if rate is None:
        rate = float(sorted(series.items())[0][1])
    return rate


def interest(principal: Paise, due: date, paid_or_today: date, k: Knowledge) -> tuple[Paise, float]:
    """Compound interest with monthly rests at 3x the Bank Rate in force on the due date
    (appointed-day basis, the system default). Returns (paise, annual rate)."""
    if paid_or_today <= due:
        return 0, 0.0
    annual = int(k.value("msmed.interest", "multiplier")) * bank_rate_on(due, k)
    months = (paid_or_today - due).days / (365 / 12)
    value = principal * ((1 + annual / 12) ** months - 1)
    return int(round(value)), annual
