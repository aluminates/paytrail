"""Check a bill's GST lines against the decision tree and the rate in force on the bill date."""

from __future__ import annotations

from datetime import date

from paytrail.domain.enums import CheckOutcome, TaxMode
from paytrail.domain.money import Paise
from paytrail.domain.models import Check
from paytrail.knowledge import Knowledge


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
    from paytrail.verify.tds import tax_year

    window = k.value("gst.gta.forward_charge_option", "window")
    start = int(first_fy[:4])
    opens, closes = (date.fromisoformat(f"{start}-{window[key]}") for key in ("from", "to"))
    if not opens <= filed_on <= closes:
        return False, f"Annexure V filed on {filed_on}, outside the {opens} to {closes} window for {first_fy}"
    if tax_year(bill_date) < first_fy:
        return False, f"bill date {bill_date} is before {first_fy}, the first year of the forward-charge option"
    return True, f"Annexure V filed on {filed_on} for {first_fy}"


POS_RULE = "gst.place_of_supply.transport"


def place_of_supply(recipient_gstin: str | None, loading_state: str | None) -> str | None:
    """IGST s.12(8): a registered recipient's state; otherwise the state where the goods are handed over."""
    return recipient_gstin[:2] if recipient_gstin else loading_state


def split(gst_rate: float, subtotal: Paise, supplier_gstin: str | None, recipient_gstin: str | None,
          loading_state: str | None, k: Knowledge) -> tuple[str | None, list[tuple[str, float, Paise]]]:
    """(place of supply, [(head, rate, amount)]). No place of supply known -> (None, []): the bill is held."""
    pos = place_of_supply(recipient_gstin, loading_state)
    if pos is None or not supplier_gstin:
        return None, []
    shares = k.value(POS_RULE, "split", "intra_state" if supplier_gstin[:2] == pos else "inter_state")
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
