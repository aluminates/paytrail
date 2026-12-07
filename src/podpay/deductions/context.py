"""Build the verifier's DeductionContext for one deduction line from the evidence store."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from podpay.billing.bill import contract_for
from podpay.db import repositories as repo
from podpay.db.models import Bill, ComplianceDoc, Deduction, Operator, Shipper, Trip
from podpay.domain import clock
from podpay.domain.dates import parse_date, parse_datetime, parse_int
from podpay.knowledge import Knowledge
from podpay.verify.engine import DeductionContext
from podpay.verify.pod import classifiable_remark, remark_type, short_qty
from podpay.verify.tds import tax_year


def year_bounds(d: date) -> tuple[date, date]:
    start = date(d.year if d.month >= 4 else d.year - 1, 4, 1)
    return start, date(start.year + 1, 3, 31)


def build(session: Session, deduction: Deduction, k: Knowledge) -> DeductionContext:
    remittance = deduction.remittance
    trip = session.get(Trip, deduction.trip_id) if deduction.trip_id else None
    bill = session.get(Bill, deduction.bill_id) if deduction.bill_id else (repo.bill_for_trip(session, trip.id) if trip else None)
    shipper = session.get(Shipper, remittance.shipper_id)
    operator = session.get(Operator, shipper.operator_id)
    contract = contract_for(session, trip) if trip else None
    pay_date = remittance.payment_date
    y0, y1 = year_bounds(pay_date)

    pod_doc, pod_fields = repo.latest_doc(session, trip.id, "pod") if trip else (None, {})
    remark = pod_fields.get("remark")
    english = classifiable_remark(pod_fields)
    t = k.models["thresholds"]
    pod = {}
    if pod_doc:
        pod = {"stamp": (pod_doc.stamp_score or 0) >= t["min_stamp_score"],
               "signature": (pod_doc.signature_score or 0) >= t["min_signature_score"],
               "remark": remark, "remark_en": english, "remark_type": remark_type(english, remark),
               "short_qty": short_qty(english, remark),
               "ocr_confidence": pod_doc.ocr_confidence, "received_date": parse_date(pod_fields.get("received_date")),
               "lr_no": pod_fields.get("lr_no")}

    events = repo.events_for(session, trip.id) if trip else []
    delivered_at = next((e["ts"] for e in reversed(events) if e["type"] in ("released", "pod_signed", "gate_out")), None)
    _, ewb_fields = repo.latest_doc(session, trip.id, "eway_bill") if trip else (None, {})
    _, wb_fields = repo.latest_doc(session, trip.id, "weighbridge") if trip else (None, {})
    trip_view = {}
    if trip:
        trip_view = {
            "route": trip.route, "distance_km": trip.distance_km, "dispatched_kg": trip.dispatched_kg,
            "delivered_kg": parse_int(wb_fields.get("net_kg")), "packages": trip.packages,
            "invoice_value": trip.invoice_value,
            "unit_value": (trip.invoice_value // trip.packages) if trip.invoice_value and trip.packages else None,
            "dispatched_at": clock.aware(trip.dispatched_at) if trip.dispatched_at else None,
            "delivered_at": clock.aware(delivered_at) if delivered_at else None,
            "eway_generated_at": parse_datetime(ewb_fields.get("generated_on")) or (clock.aware(trip.dispatched_at) if trip.dispatched_at else None),
            "booked_on": trip.booked_at.date() if trip.booked_at else None, "accepted_on": trip.accepted_on,
            "loaded_kg": trip.dispatched_kg, "permitted_kg": None,
        }

    bill_view = {}
    if bill:
        det_line = next((line for line in bill.lines if line.kind == "detention"), None)
        bill_view = {"bill_no": bill.bill_no, "bill_date": bill.bill_date, "subtotal": bill.subtotal, "gst": bill.gst,
                     "total": bill.total, "tax_mode": bill.tax_mode,
                     "freight": sum(line.amount for line in bill.lines if line.kind == "freight"),
                     "detention": {"amount": det_line.amount, "evidence_ids": det_line.evidence_ids,
                                   "hours": float(det_line.quantity)}
                     if det_line else None}

    payments = repo.payments_in_year(session, shipper.id, y0, y1)
    gross_list = [p.gross for p in payments if p.paid_on <= pay_date]
    if not any(p.paid_on == pay_date and p.gross == remittance.gross for p in payments):
        gross_list.append(remittance.gross)
    first_payment = min([p.paid_on for p in payments] + [pay_date])

    form168 = repo.compliance(session, operator.id, "form_168")
    form168_tds = None
    if form168:
        form168_tds = (form168.data or {}).get("tds_by_payer", {}).get(shipper.code)

    ledger_doc = session.query(ComplianceDoc).filter(ComplianceDoc.kind == "ledger").order_by(ComplianceDoc.id.desc()).first()
    ledger = ((ledger_doc.data or {}).get(trip.lr_no, {}) if (ledger_doc and trip) else {})

    return DeductionContext(
        reason_text=deduction.reason_text, amount=deduction.amount, payment_date=pay_date, today=clock.now().date(),
        lr_no=trip.lr_no if trip else "", referenced_lr=deduction.referenced_lr,
        bill=bill_view,
        operator={"pan": operator.pan, "udyam_category": operator.udyam_category, "udyam_date": operator.udyam_date,
                  "issues_lr": operator.issues_lr, "forward_charge_option": operator.forward_charge_option},
        shipper={"name": shipper.name, "code": shipper.code, "entity_type": shipper.entity_type, "industry": shipper.industry,
                 "audit_liable": shipper.audit_liable, "gstin": shipper.gstin},
        contract={} if contract is None else {
            "credit_days": contract.credit_days, "rates": contract.rates, "free_time_hours": contract.free_time_hours,
            "detention": contract.detention, "weight_tolerance_pct": contract.weight_tolerance_pct,
            "hamali_borne_by": contract.hamali_borne_by, "requires_original_pod": contract.requires_original_pod,
            "agreed_transit_days": contract.agreed_transit_days, "penalty_clauses": contract.penalty_clauses,
            "written_agreement": contract.written_agreement},
        pod=pod, trip=trip_view,
        declaration=repo.declaration_for(session, operator.id, shipper.id, tax_year(pay_date)),
        peak_vehicles=repo.peak_vehicles(session, operator.id, y0, y1),
        first_payment_date_in_year=first_payment, payments_this_year=gross_list,
        form168_tds=form168_tds, events=events, s16_notice_received=False, ledger=ledger,
        evidence=repo.evidence_map(session, trip.id) if trip else {},
    )
