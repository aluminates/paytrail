"""Check a bill's GST lines against the decision tree and the rate in force on the bill date."""

from __future__ import annotations

from datetime import date

from podpay.domain.enums import CheckOutcome, TaxMode
from podpay.domain.money import Paise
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


def fcm_option_valid(option: str | None, filed_on: date | None, first_fy: str | None, bill_date: date,
                     k: Knowledge) -> tuple[bool, str]:
    """Annexure V: filed in the window (1 Jan-31 Mar) before the first financial year it covers."""
    if option not in (TaxMode.FCM5, TaxMode.FCM18):
        return False, "no forward-charge option"
    if not filed_on or not first_fy:
        return False, "forward charge chosen but no Annexure V filing date or year on file"
    from podpay.verify.tds import tax_year

    window = k.value("gst.gta.forward_charge_option", "window")
    start = int(first_fy[:4])
    opens, closes = (date.fromisoformat(f"{start}-{window[key]}") for key in ("from", "to"))
    if not opens <= filed_on <= closes:
        return False, f"Annexure V filed on {filed_on}, outside the {opens} to {closes} window for {first_fy}"
    if tax_year(bill_date) < first_fy:
        return False, f"bill date {bill_date} is before {first_fy}, the first year of the forward-charge option"
    return True, f"Annexure V filed on {filed_on} for {first_fy}"


def split(gst_rate: float, subtotal: Paise, supplier_gstin: str | None, recipient_gstin: str | None,
          k: Knowledge) -> tuple[str | None, list[tuple[str, float, Paise]]]:
    """(place of supply state code, [(head, rate, amount)]): CGST+SGST within a state, IGST across states."""
    pos = (recipient_gstin or supplier_gstin or "")[:2] or None
    intra = not recipient_gstin or not supplier_gstin or recipient_gstin[:2] == supplier_gstin[:2]
    shares = k.value("gst.gta.place_of_supply", "split", "intra_state" if intra else "inter_state")
    return pos, [(head, gst_rate * share, int(round(subtotal * gst_rate * share))) for head, share in shares.items()]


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
