"""Cross-match LR, e-way bill and invoice: LR number, invoice number, e-way bill number,
GSTINs (format + checksum), vehicle number."""

from __future__ import annotations

from paytrail.domain.enums import CheckOutcome
from paytrail.domain.models import Check
from paytrail.knowledge import Knowledge
from paytrail.verify.formats import eway_number_ok, gstin_valid, normalize_ref, normalize_vehicle


def _same(a: str | None, b: str | None) -> bool | None:
    if not a or not b:
        return None
    return normalize_ref(a) == normalize_ref(b)


def cross_match(trip: dict, lr: dict, ewb: dict, invoice: dict, k: Knowledge) -> list[Check]:
    checks: list[Check] = []

    def add(ok: bool | None, rule: str, good: str, bad: str, missing: str) -> None:
        if ok is None:
            checks.append(Check(rule, CheckOutcome.INFO, missing))
        else:
            checks.append(Check(rule, CheckOutcome.PASS if ok else CheckOutcome.REVIEW, good if ok else bad))

    add(_same(lr.get("lr_no"), trip.get("lr_no")), "doc.lr", "LR number matches the trip",
        f"LR photo says {lr.get('lr_no')}, trip says {trip.get('lr_no')}", "LR number not read")
    add(_same(lr.get("invoice_no"), invoice.get("invoice_no") or trip.get("invoice_no")), "doc.lr",
        "invoice number agrees on LR and invoice", "invoice number differs between LR and invoice", "invoice number not read")
    ewb_no = ewb.get("eway_bill_no") or lr.get("eway_bill_no")
    if ewb_no:
        checks.append(Check("doc.eway_bill", CheckOutcome.PASS if eway_number_ok(ewb_no, k) else CheckOutcome.REVIEW,
                            "e-way bill number is 12 digits" if eway_number_ok(ewb_no, k) else f"e-way bill number {ewb_no} is not 12 digits"))
        add(_same(ewb_no, trip.get("eway_bill_no")), "doc.eway_bill", "e-way bill number matches",
            "e-way bill number differs from the trip", "trip has no e-way bill number")
    trans_doc = ewb.get("trans_doc_no")
    if trans_doc:  # optional in Part B; a missing one is not a defect
        add(_same(trans_doc, trip.get("lr_no")), "doc.eway_bill", "LR number in Part B matches",
            "LR number in Part B differs", "")
    for field in ("consignor_gstin", "consignee_gstin"):
        value = lr.get(field)
        if value:
            ok = gstin_valid(value, k)
            checks.append(Check("doc.gstin", CheckOutcome.PASS if ok else CheckOutcome.REVIEW,
                                f"{field} valid" if ok else f"{field} {value} fails format/checksum"))
    if lr.get("vehicle_no") and trip.get("vehicle_no"):
        ok = normalize_vehicle(lr["vehicle_no"]) == normalize_vehicle(trip["vehicle_no"])
        checks.append(Check("doc.vehicle_no", CheckOutcome.PASS if ok else CheckOutcome.REVIEW,
                            "vehicle number matches" if ok else "vehicle number differs"))
    return checks
