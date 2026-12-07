"""The verifier's answer for each deduction line.

`refine()` turns a classifier's guess into the exact tag the evidence supports (the remittance
text says "TDS" or "shortage"; only the evidence says WHICH TDS or shortage case it is).
`evaluate()` runs the tag's checks and returns the verdicts the agent may choose from, with
the amounts computed here, never by the agent. One handler per tag in playbooks/deductions.yaml.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from paytrail.domain.enums import CheckOutcome as O
from paytrail.domain.enums import TaxMode, Verdict
from paytrail.domain.models import AllowedVerdict as A
from paytrail.domain.models import Check, TagEvaluation
from paytrail.domain.money import Paise, inr, pct
from paytrail.knowledge import Knowledge
from paytrail.verify import gst as gst_rules
from paytrail.verify import tds as tds_rules
from paytrail.verify import weight as weight_rules
from paytrail.verify.draft_check import fact
from paytrail.verify.eway import delivered_within, expiry
from paytrail.verify.formats import normalize_ref

LR_REF = re.compile(r"\bL\.?R\.?\s*(?:no\.?)?\s*[-:#]?\s*([A-Z]{0,3}[-/]?\d{3,})", re.I)


@dataclass
class DeductionContext:
    reason_text: str
    amount: Paise
    payment_date: date
    today: date
    lr_no: str
    referenced_lr: str | None = None
    bill: dict[str, Any] = field(default_factory=dict)
    operator: dict[str, Any] = field(default_factory=dict)
    shipper: dict[str, Any] = field(default_factory=dict)
    contract: dict[str, Any] = field(default_factory=dict)
    pod: dict[str, Any] = field(default_factory=dict)
    trip: dict[str, Any] = field(default_factory=dict)
    declaration: dict[str, Any] | None = None
    peak_vehicles: int = 0
    first_payment_date_in_year: date | None = None
    payments_this_year: list[Paise] = field(default_factory=list)
    form168_tds: Paise | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    s16_notice_received: bool = False
    ledger: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, int] = field(default_factory=dict)


Handler = Callable[[DeductionContext, Knowledge], TagEvaluation]
HANDLERS: dict[str, Handler] = {}


def handles(tag: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[tag] = fn
        return fn

    return register


def _eval(k: Knowledge, tag: str, checks: list[Check], allowed: list[A], ctx: DeductionContext,
          **facts: dict[str, Any]) -> TagEvaluation:
    base = {
        "lr_no": fact(ctx.lr_no, "ref"),
        "deduction_amount": fact(ctx.amount, "money"),
        "bill_no": fact(ctx.bill.get("bill_no", ""), "ref"),
        "payment_date": fact(ctx.payment_date, "date"),
        "payer": fact(ctx.shipper.get("name", ""), "text"),
    }
    for verdict in allowed:
        if verdict.amount and verdict.verdict in (Verdict.CONTEST, Verdict.PARTIAL, Verdict.FOLLOW_UP):
            base.setdefault("contest_amount", fact(verdict.amount, "money"))
    if k.tag(tag).get("family") == "tds":  # a TDS reply names Form 140 / 131: give the model the names as facts
        base.update(_form_names(k))
    base.update(facts)
    return TagEvaluation(tag=tag, checks=checks, allowed=allowed, facts=base,
                         legal_basis=list(k.tag(tag).get("legal_basis", [])))


def _tol(k: Knowledge) -> Paise:
    return tds_rules.tolerance(k)


# ---------------------------------------------------------------------------------------------
# refine
# ---------------------------------------------------------------------------------------------


def referenced_lr(reason_text: str) -> str | None:
    m = LR_REF.search(reason_text or "")
    return m.group(1) if m else None


def _declaration_ok(ctx: DeductionContext, k: Knowledge) -> tuple[bool, list[str]]:
    return tds_rules.declaration_valid(ctx.declaration, ctx.payment_date, ctx.first_payment_date_in_year,
                                       ctx.operator.get("pan", ""), ctx.peak_vehicles, k)


def refine(tag: str | None, family: str | None, ctx: DeductionContext, k: Knowledge) -> str:
    ref = ctx.referenced_lr or referenced_lr(ctx.reason_text)
    if ref and normalize_ref(ref) != normalize_ref(ctx.lr_no):
        ctx.referenced_lr = ref
        return "CROSS_LR_ADJUSTMENT"
    if tag is None and family is None:
        small = int(k.defaults["waive_below_inr"]) * 100
        return "SMALL_DIFFERENCE" if ctx.amount < small else "UNEXPLAINED"
    family = family or k.tag(tag).get("family")
    if family == "tds" and tag not in ("TDS_NOT_IN_168",):
        if ctx.declaration and _declaration_ok(ctx, k)[0]:
            return "TDS_EXEMPT_DECLARED"
        if not tds_rules.threshold_crossed(ctx.payments_this_year or [ctx.bill.get("total", 0)], k):
            return "TDS_BELOW_THRESHOLD"
        base = ctx.bill.get("subtotal", 0)
        if ctx.amount - tds_rules.expected_tds(base, ctx.operator.get("pan"), k) > _tol(k):
            if ctx.bill.get("tax_mode") in (TaxMode.FCM5, TaxMode.FCM18) and ctx.bill.get("gst", 0):
                return "TDS_ON_GST"
            return "TDS_WRONG_RATE"
        return "TDS_VALID"
    if family == "shortage" and tag not in ("DAMAGE_DEDUCTION", "INSURANCE_CLAIM_RECOVERY"):
        if ctx.pod.get("remark_type") in ("short", "under_protest"):
            return "SHORTAGE_POD_REMARK"
        dispatched, delivered = ctx.trip.get("dispatched_kg"), ctx.trip.get("delivered_kg")
        tol = weight_rules.tolerance_pct(ctx.contract.get("weight_tolerance_pct"), ctx.shipper.get("industry", ""), k)
        if dispatched and delivered and dispatched != delivered and tol is not None:
            return "SHORTAGE_WITHIN_TOLERANCE"
        return "SHORTAGE_POD_CLEAN"
    if tag is None:
        return "UNEXPLAINED"
    return tag


def evaluate(tag: str, ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    handler = HANDLERS.get(tag, HANDLERS["UNEXPLAINED"])
    return handler(ctx, k)


# ---------------------------------------------------------------------------------------------
# TDS
# ---------------------------------------------------------------------------------------------


@handles("TDS_EXEMPT_DECLARED")
def _tds_exempt(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    ok, problems = _declaration_ok(ctx, k)
    checks = [Check("tds.exemption.transporter", O.PASS if ok else O.FAIL,
                    "valid s.393(4) declaration on file before the first payment" if ok else "; ".join(problems))]
    decl = ctx.declaration or {}
    facts = {"tax_year": fact(tds_rules.tax_year(ctx.payment_date)),
             "declaration_date": fact(decl.get("sent_date") or decl.get("signed_date"), "date")}
    if ok:
        return _eval(k, "TDS_EXEMPT_DECLARED", checks, [A(Verdict.CONTEST, ctx.amount)], ctx, **facts)
    return _eval(k, "TDS_EXEMPT_DECLARED", checks,
                 [A(Verdict.ACCEPT, 0, "TDS was correct; send the declaration now for future payments")], ctx, **facts)


@handles("TDS_WRONG_RATE")
def _tds_rate(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    base = ctx.bill.get("subtotal", 0)
    rate = tds_rules.expected_rate(ctx.operator.get("pan"), k)
    expected = tds_rules.expected_tds(base, ctx.operator.get("pan"), k)
    excess = ctx.amount - expected
    checks = [Check("tds.contractor.rate", O.FAIL if excess > _tol(k) else O.PASS,
                    f"expected {rate:.0%} of {base} paise = {expected}; deducted {ctx.amount}", value=excess)]
    allowed = [A(Verdict.PARTIAL, excess)] if excess > _tol(k) else [A(Verdict.ACCEPT)]
    return _eval(k, "TDS_WRONG_RATE", checks, allowed, ctx, tds_base=fact(base, "money"),
                 expected_rate=fact(rate, "pct"), expected_tds=fact(expected, "money"), excess=fact(max(0, excess), "money"))


@handles("TDS_ON_GST")
def _tds_gst(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    mode = ctx.bill.get("tax_mode")
    if mode not in (TaxMode.FCM5, TaxMode.FCM18) or not ctx.bill.get("gst"):
        return _eval(k, "TDS_ON_GST", [Check("tds.base.excludes_gst", O.INFO, "no GST on the bill (RCM): not applicable")],
                     [A(Verdict.REVIEW)], ctx)
    base = ctx.bill["subtotal"]
    applied = ctx.amount / max(1, ctx.bill["total"])
    expected = pct(base, round(applied, 4))
    excess = ctx.amount - expected
    checks = [Check("tds.base.excludes_gst", O.FAIL if excess > _tol(k) else O.PASS,
                    f"TDS appears computed on the GST-inclusive total; on the freight it is {expected}")]
    allowed = [A(Verdict.PARTIAL, excess)] if excess > _tol(k) else [A(Verdict.ACCEPT)]
    return _eval(k, "TDS_ON_GST", checks, allowed, ctx, freight_ex_gst=fact(base, "money"),
                 gst=fact(ctx.bill["gst"], "money"), excess=fact(max(0, excess), "money"))


@handles("TDS_BELOW_THRESHOLD")
def _tds_threshold(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    payments = ctx.payments_this_year or [ctx.bill.get("total", 0)]
    crossed = tds_rules.threshold_crossed(payments, k)
    checks = [Check("tds.contractor.threshold", O.PASS if not crossed else O.INFO,
                    f"largest payment {max(payments)} paise, tax-year total {sum(payments)} paise")]
    allowed = [A(Verdict.CONTEST, ctx.amount)] if not crossed else [A(Verdict.ACCEPT)]
    return _eval(k, "TDS_BELOW_THRESHOLD", checks, allowed, ctx, year_total=fact(sum(payments), "money"))


@handles("TDS_VALID")
def _tds_valid(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    checks = [Check("tds.contractor.rate", O.PASS, "rate and base are correct")]
    notes = ""
    if ctx.declaration:
        ok, problems = _declaration_ok(ctx, k)
        if not ok:
            notes = "declaration not valid for this payment: " + "; ".join(problems)
            checks.append(Check("tds.exemption.transporter", O.INFO, notes))
    elif ctx.operator.get("trucks_le_10", True):
        notes = "no s.393(4) declaration on file: send one to this payer for future payments"
        checks.append(Check("tds.exemption.transporter", O.INFO, notes))
    return _eval(k, "TDS_VALID", checks, [A(Verdict.ACCEPT, 0, notes)], ctx)


def _form_names(k: Knowledge) -> dict[str, dict[str, Any]]:
    """Form names contain digits, so drafts cite them as facts from knowledge/, never typed."""
    return {"statement_form": fact(k.value("tds.forms", "deductee_statement", "form"), "text"),
            "tds_statement_form": fact(k.value("tds.forms", "statement", "form"), "text"),
            "certificate_form": fact(k.value("tds.forms", "certificate", "form"), "text")}


@handles("TDS_NOT_IN_168")
def _tds_168(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    if ctx.form168_tds is None:
        return _eval(k, "TDS_NOT_IN_168", [Check("tds.forms", O.INFO, "Form 168 not yet available")], [A(Verdict.ACCEPT)], ctx,
                     **_form_names(k))
    gap = ctx.amount - ctx.form168_tds
    checks = [Check("tds.forms", O.FAIL if gap > _tol(k) else O.PASS,
                    f"Form 168 shows {inr(ctx.form168_tds)}; TDS deducted {inr(ctx.amount)}", value=gap)]
    allowed = [A(Verdict.FOLLOW_UP, gap)] if gap > _tol(k) else [A(Verdict.ACCEPT)]
    return _eval(k, "TDS_NOT_IN_168", checks, allowed, ctx, form168_amount=fact(ctx.form168_tds, "money"),
                 our_tds=fact(ctx.amount, "money"), **_form_names(k))


# ---------------------------------------------------------------------------------------------
# GST
# ---------------------------------------------------------------------------------------------


@handles("GST_WITHHELD_PENDING_FILING")
def _gst_withheld(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    if ctx.bill.get("tax_mode") not in (TaxMode.FCM5, TaxMode.FCM18):
        return _eval(k, "GST_WITHHELD_PENDING_FILING", [Check("gst.gta.forward_charge_option", O.REVIEW,
                     "no GST was charged (RCM), so nothing can be withheld for GSTR-1")], [A(Verdict.REVIEW)], ctx)
    filed = bool(ctx.bill.get("gstr1_reported"))
    checks = [Check("gst.gta.forward_charge_option", O.PASS if filed else O.INFO,
                    "invoice reported in GSTR-1" if filed else "invoice not yet in GSTR-1")]
    allowed = [A(Verdict.CONTEST, ctx.amount)] if filed else [A(Verdict.FOLLOW_UP, ctx.amount, "file GSTR-1 first")]
    return _eval(k, "GST_WITHHELD_PENDING_FILING", checks, allowed, ctx)


@handles("GST_BILLED_BUT_RCM")
def _gst_rcm(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    no_option = not ctx.operator.get("forward_charge_option")
    rcm_recipient = ctx.shipper.get("entity_type") in k.value("gst.gta.rcm_recipients", "recipients") or bool(ctx.shipper.get("gstin"))
    checks = [Check("gst.gta.forward_charge_option", O.FAIL if no_option else O.PASS,
                    "no Annexure V on file" if no_option else "Annexure V option on file")]
    if no_option and rcm_recipient:
        return _eval(k, "GST_BILLED_BUT_RCM", checks,
                     [A(Verdict.ACCEPT, 0, "operator error: re-issue the bill without GST, with the reverse-charge line")], ctx)
    return _eval(k, "GST_BILLED_BUT_RCM", checks, [A(Verdict.CONTEST, ctx.amount)], ctx)


@handles("GST_RATE_DISPUTE")
def _gst_rate(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    mode, bill_date = ctx.bill.get("tax_mode", "RCM5"), ctx.bill.get("bill_date", ctx.payment_date)
    expected = gst_rules.rate_for(mode, bill_date, k)
    billed = ctx.bill.get("gst", 0) / max(1, ctx.bill.get("subtotal", 1))
    ok = abs(billed - expected) < 0.001
    checks = [Check("gst.gta.rates", O.PASS if ok else O.FAIL, f"billed {billed:.0%}, rate in force {expected:.0%}")]
    return _eval(k, "GST_RATE_DISPUTE", checks, [A(Verdict.CONTEST, ctx.amount)] if ok else [A(Verdict.ACCEPT)], ctx)


# ---------------------------------------------------------------------------------------------
# Shortage / damage
# ---------------------------------------------------------------------------------------------


def _pod_facts(ctx: DeductionContext) -> dict[str, dict[str, Any]]:
    return {"pod_date": fact(ctx.pod.get("received_date") or ctx.trip.get("accepted_on"), "date",
                             ctx.evidence.get("pod_image"))}


def _s16(ctx: DeductionContext, k: Knowledge) -> Check:
    booked = ctx.trip.get("booked_on")
    if ctx.s16_notice_received:
        return Check("carriage.notice_180_days", O.INFO, "a written s.16 notice was received")
    if booked and ctx.today > booked + timedelta(days=180):
        return Check("carriage.notice_180_days", O.PASS, "no written notice within 180 days of booking (contestable_s16)")
    return Check("carriage.notice_180_days", O.INFO, "no written notice of loss or damage received")


@handles("SHORTAGE_POD_CLEAN")
def _short_clean(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    min_conf = float(k.agents["review"]["min_ocr_confidence"])
    stamp, sign = ctx.pod.get("stamp"), ctx.pod.get("signature")
    clean = ctx.pod.get("remark_type", "clean") == "clean"
    conf = float(ctx.pod.get("ocr_confidence", 1.0))
    checks = [
        Check("carriage.pod_remark_rule", O.PASS if (stamp and sign) else O.FAIL, "POD stamped and signed" if (stamp and sign) else "POD lacks stamp or signature"),
        Check("carriage.pod_remark_rule", O.PASS if clean else O.FAIL, "no shortage remark on the POD" if clean else "POD carries a remark"),
        _s16(ctx, k),
    ]
    if conf < min_conf:
        return _eval(k, "SHORTAGE_POD_CLEAN", checks + [Check("doc.pod", O.REVIEW, "POD read with low confidence")],
                     [A(Verdict.REVIEW)], ctx, **_pod_facts(ctx))
    allowed = [A(Verdict.CONTEST, ctx.amount)] if (stamp and sign and clean) else [A(Verdict.REVIEW)]
    return _eval(k, "SHORTAGE_POD_CLEAN", checks, allowed, ctx, **_pod_facts(ctx))


@handles("SHORTAGE_POD_REMARK")
def _short_remark(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    qty = ctx.pod.get("short_qty")
    unit = ctx.trip.get("unit_value")
    if qty is None or not unit:
        return _eval(k, "SHORTAGE_POD_REMARK", [Check("carriage.liability.loss_damage", O.REVIEW, "remark quantity or unit value not read")],
                     [A(Verdict.REVIEW)], ctx, **_pod_facts(ctx))
    remark_value = int(qty) * int(unit)
    checks = [Check("carriage.liability.loss_damage", O.INFO, f"POD records {qty} short; value {remark_value} paise", value=remark_value)]
    if ctx.amount <= remark_value + _tol(k):
        allowed = [A(Verdict.ACCEPT)]
    else:
        allowed = [A(Verdict.PARTIAL, ctx.amount - remark_value)]
    return _eval(k, "SHORTAGE_POD_REMARK", checks, allowed, ctx, remark_qty=fact(qty, "text"),
                 remark_value=fact(remark_value, "money"), **_pod_facts(ctx))


@handles("SHORTAGE_WITHIN_TOLERANCE")
def _short_tol(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    dispatched, delivered = int(ctx.trip.get("dispatched_kg") or 0), int(ctx.trip.get("delivered_kg") or 0)
    tol = weight_rules.tolerance_pct(ctx.contract.get("weight_tolerance_pct"), ctx.shipper.get("industry", ""), k)
    if not dispatched or not delivered or tol is None:
        return _eval(k, "SHORTAGE_WITHIN_TOLERANCE", [Check("carriage.pod_remark_rule", O.REVIEW, "weights or tolerance unknown")],
                     [A(Verdict.REVIEW)], ctx)
    loss = weight_rules.shortage_pct(dispatched, delivered)
    within = weight_rules.within(dispatched, delivered, tol)
    checks = [Check("carriage.pod_remark_rule", O.PASS if within else O.FAIL,
                    f"transit loss {loss:.3f}% against tolerance {tol}%", value=round(loss, 3))]
    facts = {"dispatched_kg": fact(dispatched, "text"), "delivered_kg": fact(delivered, "text"),
             "tolerance_pct": fact(tol / 100, "pct"), "loss_pct": fact(round(loss, 3) / 100, "pct")}
    if within:
        return _eval(k, "SHORTAGE_WITHIN_TOLERANCE", checks, [A(Verdict.CONTEST, ctx.amount)], ctx, **facts)
    per_kg = (ctx.trip.get("invoice_value") or 0) / max(1, dispatched)
    excess_kg = (dispatched - delivered) - dispatched * tol / 100
    fair = int(round(excess_kg * per_kg))
    allowed = [A(Verdict.PARTIAL, ctx.amount - fair)] if ctx.amount - fair > _tol(k) else [A(Verdict.ACCEPT)]
    return _eval(k, "SHORTAGE_WITHIN_TOLERANCE", checks, allowed, ctx, fair_value=fact(fair, "money"), **facts)


@handles("DAMAGE_DEDUCTION")
def _damage(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    kind = ctx.pod.get("remark_type", "clean")
    checks = [Check("carriage.pod_remark_rule", O.PASS if kind == "clean" else O.INFO, f"POD remark: {kind}"), _s16(ctx, k)]
    allowed = [A(Verdict.CONTEST, ctx.amount)] if kind == "clean" and ctx.pod.get("stamp") else [A(Verdict.REVIEW)]
    return _eval(k, "DAMAGE_DEDUCTION", checks, allowed, ctx, **_pod_facts(ctx))


@handles("INSURANCE_CLAIM_RECOVERY")
def _insurance(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    kind = ctx.pod.get("remark_type", "clean")
    checks = [Check("carriage.pod_remark_rule", O.INFO, f"POD remark: {kind}"), _s16(ctx, k)]
    allowed = [A(Verdict.CONTEST, ctx.amount, "owner reviews")] if kind == "clean" and not ctx.s16_notice_received else [A(Verdict.REVIEW)]
    return _eval(k, "INSURANCE_CLAIM_RECOVERY", checks, allowed, ctx, **_pod_facts(ctx))


# ---------------------------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------------------------


@handles("LATE_DELIVERY_PENALTY")
def _late(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    t = ctx.trip
    checks: list[Check] = []
    on_time = None
    if t.get("dispatched_at") and t.get("delivered_at") and ctx.contract.get("agreed_transit_days"):
        days = (t["delivered_at"].date() - t["dispatched_at"].date()).days
        on_time = days <= int(ctx.contract["agreed_transit_days"])
        checks.append(Check("carriage.liability.delay_cap", O.PASS if on_time else O.FAIL,
                            f"delivered in {days} days; agreed {ctx.contract['agreed_transit_days']}"))
    if t.get("eway_generated_at") and t.get("delivered_at") and t.get("distance_km"):
        within = delivered_within(t["eway_generated_at"], t["distance_km"], t["delivered_at"], k)
        checks.append(Check("doc.eway_bill", O.PASS if within else O.FAIL,
                            f"delivered {'within' if within else 'after'} e-way bill validity (till {expiry(t['eway_generated_at'], t['distance_km'], k):%d %b %H:%M})"))
        if on_time is None:
            on_time = within
    freight = ctx.bill.get("freight", 0)
    facts = {"freight": fact(freight, "money")}
    if on_time:
        return _eval(k, "LATE_DELIVERY_PENALTY", checks, [A(Verdict.CONTEST, ctx.amount)], ctx, **facts)
    if ctx.amount > freight > 0:
        checks.append(Check("carriage.liability.delay_cap", O.FAIL, "penalty exceeds the freight charged"))
        return _eval(k, "LATE_DELIVERY_PENALTY", checks, [A(Verdict.PARTIAL, ctx.amount - freight)], ctx, **facts)
    if "late_delivery" in (ctx.contract.get("penalty_clauses") or {}):
        return _eval(k, "LATE_DELIVERY_PENALTY", checks, [A(Verdict.ACCEPT)], ctx, **facts)
    return _eval(k, "LATE_DELIVERY_PENALTY", checks, [A(Verdict.REVIEW)], ctx, **facts)


@handles("POD_LATE_SUBMISSION")
def _pod_late(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    clause = (ctx.contract.get("penalty_clauses") or {}).get("pod_submission_days")
    if clause is None:
        return _eval(k, "POD_LATE_SUBMISSION", [Check("contract.unilateral_set_off", O.PASS, "no POD-submission clause agreed")],
                     [A(Verdict.CONTEST, ctx.amount)], ctx)
    submitted, delivered = ctx.trip.get("pod_submitted_on"), ctx.trip.get("accepted_on")
    late = bool(submitted and delivered and (submitted - delivered).days > int(clause))
    return _eval(k, "POD_LATE_SUBMISSION", [Check("contract.unilateral_set_off", O.FAIL if late else O.PASS, f"clause: {clause} days")],
                 [A(Verdict.ACCEPT)] if late else [A(Verdict.CONTEST, ctx.amount)], ctx)


@handles("NON_PLACEMENT_PENALTY")
def _non_placement(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    clause = (ctx.contract.get("penalty_clauses") or {}).get("non_placement")
    if clause is None:
        return _eval(k, "NON_PLACEMENT_PENALTY", [Check("contract.unilateral_set_off", O.PASS, "no non-placement clause agreed")],
                     [A(Verdict.CONTEST, ctx.amount)], ctx)
    return _eval(k, "NON_PLACEMENT_PENALTY", [Check("contract.unilateral_set_off", O.REVIEW, "clause exists: owner checks the indent")],
                 [A(Verdict.REVIEW)], ctx)


@handles("EWB_EXPIRY_FINE")
def _ewb_fine(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    t = ctx.trip
    if t.get("eway_generated_at") and t.get("delivered_at"):
        within = delivered_within(t["eway_generated_at"], t["distance_km"], t["delivered_at"], k)
        return _eval(k, "EWB_EXPIRY_FINE", [Check("doc.eway_bill", O.PASS if within else O.FAIL, "delivery vs e-way bill validity")],
                     [A(Verdict.CONTEST, ctx.amount)] if within else [A(Verdict.REVIEW)], ctx)
    return _eval(k, "EWB_EXPIRY_FINE", [Check("doc.eway_bill", O.REVIEW, "e-way bill times unknown")], [A(Verdict.REVIEW)], ctx)


# ---------------------------------------------------------------------------------------------
# Charges
# ---------------------------------------------------------------------------------------------


@handles("DETENTION_DISALLOWED")
def _detention(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    det = ctx.bill.get("detention") or {}
    terms = bool(ctx.contract.get("detention"))
    bracketed = bool(det.get("evidence_ids"))
    checks = [Check("contract.detention", O.PASS if terms else O.REVIEW, "detention terms agreed" if terms else "no agreed detention terms"),
              Check("contract.detention", O.PASS if bracketed else O.REVIEW, "arrival and release bracketed by two sources" if bracketed else "timestamps not bracketed")]
    facts = {"detention_hours": fact(det.get("hours", 0), "hours")}
    if terms and bracketed:
        return _eval(k, "DETENTION_DISALLOWED", checks, [A(Verdict.CONTEST, ctx.amount)], ctx, **facts)
    return _eval(k, "DETENTION_DISALLOWED", checks, [A(Verdict.REVIEW, 0, "goodwill request: relationship layer decides")], ctx, **facts)


@handles("UNAGREED_CHARGE")
def _unagreed(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    clauses = ctx.contract.get("penalty_clauses") or {}
    agreed = any(word in ctx.reason_text.lower() for word in clauses)
    checks = [Check("contract.unilateral_set_off", O.INFO if agreed else O.PASS, "charge found in the agreement" if agreed else "charge not in the agreement")]
    return _eval(k, "UNAGREED_CHARGE", checks, [A(Verdict.ACCEPT)] if agreed else [A(Verdict.CONTEST, ctx.amount)], ctx)


@handles("HAMALI_UNLOADING")
def _hamali(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    who = ctx.contract.get("hamali_borne_by", "")
    checks = [Check("contract.unilateral_set_off", O.INFO, f"contract: hamali borne by {who or 'not stated'}")]
    if who in ("consignee", "consignor", "shipper"):
        return _eval(k, "HAMALI_UNLOADING", checks, [A(Verdict.CONTEST, ctx.amount)], ctx)
    if who == "transporter":
        return _eval(k, "HAMALI_UNLOADING", checks, [A(Verdict.ACCEPT)], ctx)
    return _eval(k, "HAMALI_UNLOADING", checks, [A(Verdict.REVIEW)], ctx)


@handles("RATE_DIFFERENCE")
def _rate_diff(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    agreed = (ctx.contract.get("rates") or {}).get(ctx.trip.get("route", ""))
    billed = ctx.bill.get("freight", 0)
    if agreed and billed == agreed:
        return _eval(k, "RATE_DIFFERENCE", [Check("contract.unilateral_set_off", O.PASS, "billed at the agreed rate")],
                     [A(Verdict.CONTEST, ctx.amount)], ctx, agreed_freight=fact(agreed, "money"))
    return _eval(k, "RATE_DIFFERENCE", [Check("contract.unilateral_set_off", O.REVIEW, "agreed rate not evidenced")], [A(Verdict.REVIEW)], ctx)


@handles("ADVANCE_ADJUSTMENT")
def _advance(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    advance = int(ctx.ledger.get("advance", 0))
    checks = [Check("contract.unilateral_set_off", O.INFO, f"ledger shows advance {advance} paise")]
    if advance and abs(advance - ctx.amount) <= _tol(k):
        return _eval(k, "ADVANCE_ADJUSTMENT", checks, [A(Verdict.ACCEPT)], ctx)
    if ctx.amount > advance:
        return _eval(k, "ADVANCE_ADJUSTMENT", checks, [A(Verdict.PARTIAL, ctx.amount - advance)], ctx, advance=fact(advance, "money"))
    return _eval(k, "ADVANCE_ADJUSTMENT", checks, [A(Verdict.REVIEW)], ctx)


@handles("OVERLOAD_PENALTY")
def _overload(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    loaded, permitted = ctx.trip.get("loaded_kg"), ctx.trip.get("permitted_kg")
    if loaded and permitted:
        ok = loaded <= permitted
        return _eval(k, "OVERLOAD_PENALTY", [Check("contract.unilateral_set_off", O.PASS if ok else O.FAIL, f"loaded {loaded} kg, permitted {permitted} kg")],
                     [A(Verdict.CONTEST, ctx.amount)] if ok else [A(Verdict.REVIEW)], ctx)
    return _eval(k, "OVERLOAD_PENALTY", [Check("contract.unilateral_set_off", O.REVIEW, "weighbridge data missing")], [A(Verdict.REVIEW)], ctx)


@handles("GPS_NONCOMPLIANCE_PENALTY")
def _gps(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    agreed = "gps" in (ctx.contract.get("penalty_clauses") or {})
    return _eval(k, "GPS_NONCOMPLIANCE_PENALTY", [Check("contract.unilateral_set_off", O.INFO, f"GPS clause {'agreed' if agreed else 'absent'}")],
                 [A(Verdict.ACCEPT)] if agreed else [A(Verdict.CONTEST, ctx.amount)], ctx)


@handles("CHALLAN_TOLL_RECOVERY")
def _challan(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    if ctx.contract.get("toll_included"):
        return _eval(k, "CHALLAN_TOLL_RECOVERY", [Check("contract.unilateral_set_off", O.PASS, "toll included in the agreed freight")],
                     [A(Verdict.CONTEST, ctx.amount)], ctx)
    return _eval(k, "CHALLAN_TOLL_RECOVERY", [Check("contract.unilateral_set_off", O.REVIEW, "match challan to vehicle and trip window")],
                 [A(Verdict.REVIEW)], ctx)


@handles("BROKER_COMMISSION")
def _broker(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    rate = ctx.ledger.get("broker_commission_pct")
    if rate is None:
        return _eval(k, "BROKER_COMMISSION", [Check("contract.unilateral_set_off", O.REVIEW, "no broker on this booking")], [A(Verdict.REVIEW)], ctx)
    agreed = pct(ctx.bill.get("freight", 0), float(rate))
    excess = ctx.amount - agreed
    return _eval(k, "BROKER_COMMISSION", [Check("contract.unilateral_set_off", O.INFO, f"agreed commission {agreed} paise")],
                 [A(Verdict.PARTIAL, excess)] if excess > _tol(k) else [A(Verdict.ACCEPT)], ctx)


@handles("POD_LOST_ORIGINAL")
def _pod_lost(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    required = ctx.contract.get("requires_original_pod", False)
    courier = ctx.trip.get("pod_courier_ref")
    checks = [Check("contract.unilateral_set_off", O.INFO, f"original POD {'required' if required else 'not required'} by contract")]
    if not required or courier:
        return _eval(k, "POD_LOST_ORIGINAL", checks, [A(Verdict.CONTEST, ctx.amount)], ctx, **_pod_facts(ctx))
    return _eval(k, "POD_LOST_ORIGINAL", checks, [A(Verdict.FOLLOW_UP, ctx.amount, "courier the original")], ctx)


# ---------------------------------------------------------------------------------------------
# Misc / receivable
# ---------------------------------------------------------------------------------------------


@handles("PAYMENT_CHARGES")
def _bank(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    small = int(k.defaults["waive_below_inr"]) * 100
    return _eval(k, "PAYMENT_CHARGES", [Check("contract.unilateral_set_off", O.INFO, "bank/payment charges")],
                 [A(Verdict.ACCEPT)] if ctx.amount < small else [A(Verdict.CONTEST, ctx.amount)], ctx)


@handles("SMALL_DIFFERENCE")
def _small(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    return _eval(k, "SMALL_DIFFERENCE", [Check("contract.unilateral_set_off", O.INFO, "below the waive threshold")], [A(Verdict.ACCEPT)], ctx)


@handles("CROSS_LR_ADJUSTMENT")
def _cross(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    ref = ctx.referenced_lr or referenced_lr(ctx.reason_text)
    return _eval(k, "CROSS_LR_ADJUSTMENT", [Check("contract.unilateral_set_off", O.REVIEW, f"deduction made against another LR ({ref})")],
                 [A(Verdict.REVIEW, 0, "re-run the referenced deduction under its own tag")], ctx,
                 referenced_lr=fact(ref or "", "ref"))


@handles("DUPLICATE_PAYMENT_RECOVERY")
def _dup(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    receipts = int(ctx.ledger.get("receipts_for_bill", 0))
    return _eval(k, "DUPLICATE_PAYMENT_RECOVERY", [Check("contract.unilateral_set_off", O.INFO, f"ledger shows {receipts} receipt(s) for this bill")],
                 [A(Verdict.ACCEPT)] if receipts > 1 else [A(Verdict.CONTEST, ctx.amount)], ctx)


@handles("MSMED_INTEREST_OMITTED")
def _msmed(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    interest = int(ctx.ledger.get("msmed_interest", 0))
    return _eval(k, "MSMED_INTEREST_OMITTED", [Check("msmed.interest", O.INFO, f"s.16 interest {interest} paise")],
                 [A(Verdict.REVIEW, interest, "relationship layer decides whether to claim")], ctx,
                 interest=fact(interest, "money"), due_date=fact(ctx.ledger.get("due_date"), "date"))


@handles("UNEXPLAINED")
def _unexplained(ctx: DeductionContext, k: Knowledge) -> TagEvaluation:
    return _eval(k, "UNEXPLAINED", [Check("contract.unilateral_set_off", O.REVIEW, "no reason given or classifier unsure")],
                 [A(Verdict.REVIEW, 0, "ask the payer for the reason and the supporting document")], ctx)
