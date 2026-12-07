"""Freight bill assembly. Python computes every amount; every line links to its evidence."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paytrail.billing.gst_tree import TaxDecision, decide
from paytrail.db.models import Bill, BillLine, Contract, Operator, Shipper, Trip
from paytrail.domain import clock
from paytrail.domain.enums import TaxMode
from paytrail.knowledge import Knowledge
from paytrail.verify.detention import DetentionResult
from paytrail.verify.gst import split
from paytrail.verify.tds import tax_year


def contract_for(session: Session, trip: Trip) -> Contract | None:
    return session.scalars(select(Contract).where(Contract.shipper_id == trip.shipper_id)
                           .order_by(Contract.valid_from.desc())).first()


def freight_amount(trip: Trip, contract: Contract) -> int:
    rate = int((contract.rates or {}).get(trip.route, 0))
    if contract.rate_basis == "tonne":
        tonnes = (trip.dispatched_kg or 0) / 1000
        return int(round(rate * tonnes))
    return rate


def next_bill_no(session: Session, operator: Operator) -> str:
    year = tax_year(clock.now().date())
    count = session.scalar(select(func.count(Bill.id)).where(Bill.version == 1)) or 0  # versions reuse a number
    initials = "".join(w[0] for w in operator.name.split()[:2]).upper()
    return f"{initials}/{year}/{count + 1:04d}"


def build_bill(session: Session, trip: Trip, detention: DetentionResult | None, k: Knowledge,
               evidence: dict[str, int], supersedes: Bill | None = None) -> tuple[Bill, TaxDecision]:
    """supersedes: an unsent bill rebuilt because late evidence changed an amount. The new version
    keeps its number with a version suffix, so the invoice series has no gap."""
    operator = session.get(Operator, trip.operator_id)
    shipper = session.get(Shipper, trip.shipper_id)
    contract = contract_for(session, trip)
    if contract is None:
        raise ValueError(f"no contract for shipper {shipper.code}")
    freight = freight_amount(trip, contract)
    lines = [BillLine(kind="freight",
                      description=f"Freight {trip.route} by {trip.vehicle_no}, LR {trip.lr_no} ({trip.goods})",
                      quantity=1, rate=freight, amount=freight,
                      evidence_ids=[v for key, v in evidence.items() if key in ("lr_image", "pod_image", "rate_card")])]
    if detention and detention.claimable:
        lines.append(BillLine(kind="detention",
                              description=f"Detention in relation to transport of goods: {detention.hours:g} h beyond free time "
                                          f"({detention.days} day(s)), LR {trip.lr_no}",
                              quantity=detention.hours, rate=detention.amount // max(1, detention.days or 1),
                              amount=detention.amount, evidence_ids=list(detention.evidence_ids),
                              flags=["detention_gst_classification"]))
    subtotal = sum(line.amount for line in lines)
    today = clock.now().date()
    decision = decide(issues_lr=operator.issues_lr, forward_charge_option=operator.forward_charge_option,
                      recipient_entity=shipper.entity_type, recipient_gstin=shipper.gstin, goods=trip.goods,
                      freight=subtotal, bill_date=today, k=k, annexure_v_filed_on=operator.annexure_v_filed_on,
                      annexure_v_fy=operator.annexure_v_fy)
    place_of_supply, heads = (split(decision.rate, subtotal, operator.gstin, shipper.gstin, trip.from_state, k)
                              if decision.rate else (None, []))
    for head, rate, amount in heads:
        lines.append(BillLine(kind="gst", tax_head=head, description=f"{head.upper()} {rate * 100:g}% ({decision.mode})",
                              quantity=1, rate=amount, amount=amount, evidence_ids=[]))
    gst = sum(amount for _, _, amount in heads)
    version = supersedes.version + 1 if supersedes else 1
    bill_no = f"{supersedes.bill_no.split('-v')[0]}-v{version}" if supersedes else next_bill_no(session, operator)
    bill = Bill(trip_id=trip.id, bill_no=bill_no, version=version, supersedes_id=supersedes.id if supersedes else None,
                bill_date=today, tax_mode=decision.mode,
                tax_note=decision.note, subtotal=subtotal, gst=gst, total=subtotal + gst, status="draft",
                place_of_supply=place_of_supply, knowledge_version=k.version, lines=lines)
    if decision.flag_owner:
        bill.hold_reason = "GST treatment needs the owner's decision"
    elif decision.rate and not heads:
        bill.hold_reason = "Place of supply unknown: unregistered recipient and no loading state on the trip (IGST s.12(8))"
    session.add(bill)
    session.flush()
    return bill, decision


def is_rcm(bill: Bill) -> bool:
    return bill.tax_mode == TaxMode.RCM5
