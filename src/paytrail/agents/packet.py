"""Loop 2: tailor the bill packet. A fixed workflow for ordinary payers; the agent only for
payers whose history shows rejections or frequent deductions."""

from __future__ import annotations

from sqlalchemy.orm import Session

from paytrail.agents import prompts
from paytrail.agents.runtime import AgentSpec, Tool, run
from paytrail.agents.schemas import BILL_PACKET
from paytrail.agents.tools import declaration_evidence, evidence_ids_for_trip, trip_tools
from paytrail.db import repositories as repo
from paytrail.db.models import Bill, Contract, Message, Operator, Shipper, Trip
from paytrail.knowledge import Knowledge
from paytrail.outbox.outbox import create_draft
from paytrail.read.pii import PiiMap
from paytrail.read.sie_client import SIEGateway
from paytrail.relationship.profile import profile
from paytrail.relationship.tailoring import tailor
from paytrail.verify import draft_check
from paytrail.verify.draft_check import fact
from paytrail.verify.tds import tax_year

COURIER_NOTE = "\nThe original proof of delivery is being sent to you by courier."
FIXED_NOTE = ("Dear {{fact:payer}} accounts team,\nPlease find bill {{fact:bill_no}} for LR {{fact:lr_no}} "
              "({{fact:route}}) for {{fact:bill_total}}, with the stamped proof of delivery attached. "
              "{{fact:tax_note}}\nPayment is due by {{fact:due_date}}. Thank you.")


def bill_facts(session: Session, bill: Bill, trip: Trip, shipper: Shipper, contract: Contract | None) -> dict:
    from paytrail.verify.msmed import due_date

    facts = {"payer": fact(shipper.name), "bill_no": fact(bill.bill_no, "ref"), "lr_no": fact(trip.lr_no, "ref"),
             "route": fact(trip.route), "bill_total": fact(bill.total, "money"), "tax_note": fact(bill.tax_note)}
    if trip.accepted_on and contract:
        from paytrail.knowledge import get_knowledge

        facts["due_date"] = fact(due_date(trip.accepted_on, contract.credit_days, contract.written_agreement, get_knowledge()), "date")
    else:
        facts["due_date"] = fact(bill.bill_date, "date")
    det = next((line for line in bill.lines if line.kind == "detention"), None)
    if det:
        facts["detention_amount"] = fact(det.amount, "money")
        facts["detention_hours"] = fact(det.quantity, "hours")
    return facts


def unusual(session: Session, shipper: Shipper) -> bool:
    p = profile(session, shipper)
    return (p.get("dispute_rate") or 0) >= 0.3


def packet_attachments(session: Session, bill: Bill, trip: Trip, contract: Contract | None, k: Knowledge):
    """The payer's tailoring plus the fixed attachments (POD, LR), in the order they are sent."""
    ev = repo.evidence_map(session, trip.id)
    tailored = tailor(session, bill, trip, contract, k)
    base = [ev[r] for r in ("pod_image", "lr_image") if r in ev]
    return tailored, base + [a for a in tailored.attachments if a not in base]


def run_packet(session: Session, bill: Bill, trip: Trip, k: Knowledge, gateway: SIEGateway,
               feedback: str | None = None) -> Message | None:
    shipper = session.get(Shipper, trip.shipper_id)
    operator = session.get(Operator, trip.operator_id)
    from paytrail.billing.bill import contract_for

    contract = contract_for(session, trip)
    facts = bill_facts(session, bill, trip, shipper, contract)
    ev = repo.evidence_map(session, trip.id)
    tailored, base_attach = packet_attachments(session, bill, trip, contract, k)
    if tailored.hold:
        bill.status, bill.hold_reason = "held", tailored.hold
        repo.open_review(session, f"bill:{bill.id}", "bill_held", tailored.hold, trip.id)
        return None
    allowed_ids = evidence_ids_for_trip(session, trip.id) | set(tailored.attachments)
    decl = declaration_evidence(session, operator.id, shipper.id, tax_year(bill.bill_date))
    if decl:
        allowed_ids.add(decl)
    note = FIXED_NOTE + (COURIER_NOTE if tailored.courier_note else "")
    facts["_tailoring"] = tailored.reasons  # shown to the owner: "attached because ..."

    if not unusual(session, shipper) and feedback is None:
        return create_draft(session, k, gateway, audience="shipper", to=shipper.contact_phone, language="en",
                            template=note, facts=facts, loop="bill", attachments=base_attach, trip_id=trip.id)

    def judge(sub: dict) -> list[str]:
        problems = draft_check.check(sub.get("cover_note_template", ""), facts, k)
        bad = [a for a in sub.get("attachments", []) if a not in allowed_ids]
        if bad:
            problems.append(f"attachments {bad} are not evidence of this trip")
        return problems

    mock_attach = base_attach + [ev[r] for r in ("gate_pass_image",) if r in ev] + ([decl] if decl else [])
    spec = AgentSpec(
        loop="packet", subject=f"bill:{bill.id}", system=prompts.system("packet.md", operator.name), task=(
            f"Bill {bill.bill_no} for trip {trip.code} to {shipper.name}. Fact keys: {sorted(x for x in facts if x[0] != '_')}. "
            f"Already attached by the payer's rules: {tailored.attachments} ({'; '.join(tailored.reasons) or 'none'})."
            + (f" Owner feedback: {feedback}" if feedback else "")),
        tools=trip_tools(session, trip),
        submit=Tool("submit_bill_packet", "Submit the attachments and cover note (goes to the owner).", BILL_PACKET, judge),
        mock_plan=[("get_evidence", {}), ("get_check_results", {})],
        mock_policy=lambda _: {"attachments": mock_attach, "hold_bill": False, "hold_reason": "",
                               "cover_note_template": note, "language": "en"},
    )
    pii = PiiMap()
    result = run(session, spec, k, pii)
    if result.submission is None:
        repo.open_review(session, f"bill:{bill.id}", "agent_failed", f"packet agent: {result.stopped}", trip.id)
        return None
    if result.submission.get("hold_bill"):
        bill.status, bill.hold_reason = "held", result.submission.get("hold_reason")
        repo.open_review(session, f"bill:{bill.id}", "bill_held", bill.hold_reason or "", trip.id)
        return None
    return create_draft(session, k, gateway, audience="shipper", to=shipper.contact_phone,
                        language=result.submission.get("language", "en"), template=result.submission["cover_note_template"],
                        facts=facts, loop="bill", trip_id=trip.id,
                        attachments=list(dict.fromkeys(result.submission.get("attachments", []) + tailored.attachments)),
                        agent_run_id=result.run_id, pii_reverse=pii.reverse)
