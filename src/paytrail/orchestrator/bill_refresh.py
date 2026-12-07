"""Late evidence on a bill that is still waiting for the owner (Task D).

A gate pass, weighbridge slip, voice note or POD retake can arrive after the bill was drafted. While
the bill's message is drafted or awaiting approval:
  - same detention amount: re-tailor the packet (the timestamp sheet is re-rendered) and swap the
    draft's attachments in place, keeping the replaced ids in superseded_attachments;
  - different detention amount: never change the bill silently. Rebuild it as a new version, mark the
    old bill and its draft superseded, draft again through the normal checks, and tell the owner.
Once the bill is sent nothing changes; the evidence is kept for a later detention dispute."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.agents.packet import packet_attachments, run_packet
from paytrail.billing.bill import build_bill as assemble_bill
from paytrail.billing.bill import contract_for
from paytrail.db import repositories as repo
from paytrail.db.models import Bill, Evidence, Message, Trip
from paytrail.domain import clock
from paytrail.domain.enums import MessageState
from paytrail.domain.money import inr
from paytrail.knowledge import Knowledge
from paytrail.outbox.outbox import notify_owner_text
from paytrail.read.sie_client import SIEGateway
from paytrail.verify.detention import compute as compute_detention

PENDING = (MessageState.DRAFTED, MessageState.AWAITING_APPROVAL)
WHAT = {"gate_pass_image": "gate pass", "weighbridge_image": "weighbridge slip", "pod_image": "POD retake",
        "lr_image": "LR photo", "ewb_image": "e-way bill photo", "invoice_image": "invoice photo"}


def describe(ev: Evidence) -> str:
    role = (ev.data or {}).get("role", "")
    what = WHAT.get(role) or ("voice note" if role.startswith("voice_") else
                              "driver message" if role.startswith("text_") else "new evidence")
    return f"{what} added at {clock.aware(ev.ts).astimezone(clock.IST):%H:%M}"


def pending_bill_messages(session: Session, trip_id: int) -> list[Message]:
    return list(session.scalars(select(Message).where(Message.trip_id == trip_id, Message.loop == "bill",
                                                      Message.direction == "out", Message.state.in_(PENDING))).all())


def _note(message: Message, note: str) -> None:
    message.history = [*(message.history or []), {"at": clock.now().isoformat(), "note": note}]


def _detention_amount(bill: Bill) -> int:
    return sum(line.amount for line in bill.lines if line.kind == "detention")


def refresh(session: Session, trip: Trip, evidence: Evidence, k: Knowledge, gateway: SIEGateway) -> str:
    """Returns what happened: unchanged | attachments_updated | bill_rebuilt | not_pending."""
    bill = repo.bill_for_trip(session, trip.id)
    messages = pending_bill_messages(session, trip.id)
    if bill is None or bill.status != "draft" or not messages:
        return "not_pending"
    what = describe(evidence)
    contract = contract_for(session, trip)
    detention = compute_detention(repo.events_for(session, trip.id), contract.free_time_hours if contract else None,
                                  contract.detention if contract else None)
    old_amount, new_amount = _detention_amount(bill), detention.amount if detention.claimable else 0
    if new_amount != old_amount:
        return _rebuild(session, trip, bill, messages, detention, what, old_amount, new_amount, k, gateway)

    tailored, wanted = packet_attachments(session, bill, trip, contract, k)
    by_role = {(session.get(Evidence, a).data or {}).get("role"): a for a in wanted}
    changed = "unchanged"
    for message in messages:
        kept, replaced = [], []
        for a in message.attachments or []:
            new = by_role.get((session.get(Evidence, a).data or {}).get("role"), a)
            if new != a:
                replaced.append(a)
            if new not in kept:
                kept.append(new)
        kept += [a for a in wanted if a not in kept]
        if kept == list(message.attachments or []):
            continue
        sheet = any((session.get(Evidence, a).data or {}).get("role") == "timestamp_sheet" for a in kept)
        note = f"{'Timestamp sheet' if sheet else 'Attachments'} updated: {what}"
        message.superseded_attachments = [*(message.superseded_attachments or []),
                                          *[a for a in message.attachments or [] if a not in kept]]
        message.attachments = kept
        message.facts = {**message.facts, "_tailoring": tailored.reasons}
        _note(message, note)
        if message.state == MessageState.AWAITING_APPROVAL:  # the owner already has the draft on his phone
            notify_owner_text(f"Draft #{message.id} (bill {bill.bill_no}) changed before sending. {note}.")
        changed = "attachments_updated"
    return changed


def _rebuild(session: Session, trip: Trip, bill: Bill, messages: list[Message], detention, what: str,
             old_amount: int, new_amount: int, k: Knowledge, gateway: SIEGateway) -> str:
    repo.save_checks(session, f"trip:{trip.id}", detention.checks, k.version)
    new_bill, decision = assemble_bill(session, trip, detention, k, repo.evidence_map(session, trip.id), supersedes=bill)
    bill.status = "superseded"
    change = f"detention changed from {inr(old_amount)} to {inr(new_amount)} ({what})"
    for message in messages:
        message.state = MessageState.SUPERSEDED
        _note(message, f"Withdrawn: bill rebuilt as {new_bill.bill_no}; {change}")
    if decision.owner_note:
        repo.open_review(session, f"bill:{new_bill.id}", "gst_option_invalid", decision.owner_note, trip.id)
    draft = None
    if new_bill.hold_reason:
        new_bill.status = "held"
        repo.open_review(session, f"bill:{new_bill.id}", "bill_held", new_bill.hold_reason, trip.id)
    else:
        draft = run_packet(session, new_bill, trip, k, gateway)
    after = (f"draft #{draft.id} waits for your approval" if draft is not None and draft.state == MessageState.AWAITING_APPROVAL
             else "it is held for review")
    notify_owner_text(f"Bill {bill.bill_no} was not sent: {change}. It is rebuilt as {new_bill.bill_no} "
                      f"for {inr(new_bill.total)}; {after}.")
    return "bill_rebuilt"
