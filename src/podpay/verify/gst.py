"""Check a bill's GST lines against the decision tree and the rate in force on the bill date."""

from __future__ import annotations

from datetime import date

from podpay.domain.enums import CheckOutcome, TaxMode
from podpay.domain.models import Check
from podpay.knowledge import Knowledge


def rate_for(mode: str, bill_date: date, k: Knowledge) -> float:
    rates = k.value("gst.gta.rates")
    if mode == TaxMode.FCM18:
        if bill_date < rates["effective_from"]:
            return float(rates["superseded"]["fcm_12"]["rate"])
        return float(rates["options"]["fcm_18"]["rate"])
    if mode == TaxMode.FCM5:
        return float(rates["options"]["fcm_5"]["rate"])
    return 0.0  # RCM: recipient pays; EXEMPT: none


def check_bill_gst(mode: str, bill_date: date, subtotal: int, gst_charged: int, expected_mode: str, k: Knowledge) -> list[Check]:
    checks = []
    if mode != expected_mode:
        checks.append(Check("gst.bill.decision_tree", CheckOutcome.FAIL, f"bill uses {mode}, the decision tree gives {expected_mode}"))
    expected = round(subtotal * rate_for(mode, bill_date, k))
    if abs(expected - gst_charged) > 100:
        checks.append(Check("gst.gta.rates", CheckOutcome.FAIL, f"GST on bill {gst_charged} paise, expected {expected}"))
    if not checks:
        checks.append(Check("gst.gta.rates", CheckOutcome.PASS, f"GST treatment {mode} is consistent", value=gst_charged))
    return checks
