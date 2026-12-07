"""Rule-based bill tailoring (knowledge/playbooks/bill_packet.yaml): from a payer's deduction history
and the contract, decide what to attach to the bill, whether to add a courier note, or to hold it.
Every choice carries a one-line reason the owner sees ("attached because ...")."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.billing.documents import store_document
from paytrail.billing.render import timestamp_sheet_html
from paytrail.db import repositories as repo
from paytrail.db.models import Bill, Contract, Deduction, Operator, Remittance, Shipper, Trip
from paytrail.knowledge import Knowledge
from paytrail.verify.detention import ARRIVAL, RELEASE
from paytrail.verify.tds import tax_year

LABELS = {"reached": "Driver reported arrival", "gate_in": "Gate in", "released": "Driver reported release",
          "gate_out": "Gate out", "pod_signed": "POD signed (consignee)"}


@dataclass
class Tailoring:
    attachments: list[int] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    courier_note: bool = False
    hold: str | None = None


def flags(session: Session, shipper: Shipper, contract: Contract | None, bill: Bill, trip: Trip, k: Knowledge) -> list[str]:
    """Names of the bill_packet rules that apply to this payer and bill."""
    seen = set(session.scalars(select(Deduction.tag).join(Remittance, Deduction.remittance_id == Remittance.id)
                               .where(Remittance.shipper_id == shipper.id, Deduction.tag.is_not(None))).all())
    out = []
    for name, rule in k.bill_packet["rules"].items():
        if rule.get("from_tags") and not seen & set(rule["from_tags"]):
            continue
        if rule.get("from_contract") and not (contract and getattr(contract, rule["from_contract"], False)):
            continue
        condition = rule.get("only_if")
        if condition == "bill_has_detention" and not any(line.kind == "detention" for line in bill.lines):
            continue
        if condition == "pod_unstamped":
            pod, _ = repo.latest_doc(session, trip.id, "pod")
            if pod is not None and (pod.stamp_score or 0) >= k.models["thresholds"]["min_stamp_score"]:
                continue
        out.append(name)
    return out


def timestamp_sheet(session: Session, bill: Bill, trip: Trip, contract: Contract | None) -> int | None:
    line = next((x for x in bill.lines if x.kind == "detention"), None)
    if line is None:
        return None
    used = set(line.evidence_ids or [])
    events = [{"ts": f"{e['ts']:%d %b %Y %H:%M}", "label": LABELS.get(e["type"], e["type"]), "source": e["source"],
               "evidence_id": e["evidence_id"], "used": e["evidence_id"] in used}
              for e in repo.events_for(session, trip.id) if e["type"] in ARRIVAL | RELEASE]
    html = timestamp_sheet_html({"trip": trip, "bill": bill, "line": line, "events": events,
                                 "operator": session.get(Operator, trip.operator_id),
                                 "shipper": session.get(Shipper, trip.shipper_id),
                                 "free_time": contract.free_time_hours if contract else ""})
    return store_document(session, trip.id, html, f"Detention timestamp sheet LR {trip.lr_no}", "timestamp_sheet",
                          bill_id=bill.id, sources=sorted({e["source"] for e in events}))


def tailor(session: Session, bill: Bill, trip: Trip, contract: Contract | None, k: Knowledge) -> Tailoring:
    shipper = session.get(Shipper, trip.shipper_id)
    evidence = repo.evidence_map(session, trip.id)
    result = Tailoring()
    for name in flags(session, shipper, contract, bill, trip, k):
        rule = k.bill_packet["rules"][name]
        if rule.get("hold"):
            result.hold = rule["reason"]
            continue
        found = []
        for kind in rule.get("attach", []):
            if kind == "declaration":
                decl = repo.declaration_for(session, trip.operator_id, shipper.id, tax_year(bill.bill_date))
                ev = decl.get("evidence_id") if decl else None
            elif kind == "timestamp_sheet":
                ev = timestamp_sheet(session, bill, trip, contract)
            else:
                ev = evidence.get(kind)
            if ev and ev not in result.attachments:
                result.attachments.append(ev)
                found.append(ev)
        if rule.get("courier_note"):
            result.courier_note = True
        if found or rule.get("courier_note"):
            result.reasons.append(rule["reason"])
    return result
