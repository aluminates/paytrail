"""Follow-up loop: the next rung of the escalation ladder after a reply, or when a date passes."""

from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.agents import prompts
from paytrail.agents.runtime import AgentSpec, Tool, run
from paytrail.agents.schemas import FOLLOWUP
from paytrail.agents.tools import case_tools
from paytrail.billing.documents import store_document
from paytrail.billing.render import interest_statement_html
from paytrail.db import repositories as repo
from paytrail.db.models import Case, Message, Operator, Payment, Shipper, Trip
from paytrail.domain import clock
from paytrail.knowledge import Knowledge
from paytrail.outbox.outbox import create_draft
from paytrail.read.pii import PiiMap
from paytrail.read.sie_client import SIEGateway
from paytrail.relationship import ladder
from paytrail.relationship.profile import profile
from paytrail.verify import draft_check, msmed
from paytrail.verify.draft_check import fact

MOCK = {
    "polite_nudge": "Dear {{fact:payer}} team, a gentle reminder that {{fact:amount}} for LR {{fact:lr_no}} is still open. "
                    "Please let us know when it will be released. Thank you.",
    "statement_of_account": "Dear {{fact:payer}} team, as per our agreed terms the amount of {{fact:amount}} for LR {{fact:lr_no}} "
                            "was due on {{fact:due_date}} under {{rule:msmed.payment_period}}. Please arrange payment.",
    "dispute_packet": "Dear {{fact:payer}} team, we are re-sending the evidence for {{fact:amount}} on LR {{fact:lr_no}}. "
                      "Please review and release the amount.",
    "s16_interest_notice": "Dear {{fact:payer}} team, {{fact:amount}} for LR {{fact:lr_no}} has been overdue since "
                           "{{fact:due_date}} ({{fact:days_late}} days). Under {{rule:msmed.interest}} interest of "
                           "{{fact:interest}} has accrued; the statement is attached. Under "
                           "{{rule:msmed.buyer_tax_disallowance}} the amount is not deductible for you until paid.",
}
MOCK_PAID_LATE = ("Dear {{fact:payer}} team, thank you for the payment of bill {{fact:bill_no}} for LR {{fact:lr_no}}. It "
                  "was due on {{fact:due_date}} and was paid {{fact:days_late}} days late. Under {{rule:msmed.interest}} "
                  "interest of {{fact:interest}} is payable on it; the statement is attached. Under "
                  "{{rule:msmed.buyer_tax_disallowance}} this interest is not deductible for you until paid. Please "
                  "release it with your next payment.")
CLAIM_PLACEHOLDERS = ("{{fact:interest}}", "{{fact:due_date}}", "{{fact:days_late}}", "{{rule:msmed.interest}}")
ODR = re.compile(r"\bODR\b|odr\.msme|msmed\.recovery|samadhaan", re.I)  # only on the owner's explicit choice


def interest_claim(session: Session, trip: Trip, k: Knowledge) -> tuple[msmed.InterestStatement | None, str]:
    """The s.16 statement for a trip's bill: to the payment date if paid, else to today."""
    from paytrail.billing.bill import contract_for

    bill = repo.bill_for_trip(session, trip.id)
    if bill is None or trip.accepted_on is None:
        return None, "no bill or no clean POD date"
    operator = session.get(Operator, trip.operator_id)
    contract = contract_for(session, trip)
    payment = session.scalars(select(Payment).where(Payment.bill_id == bill.id).order_by(Payment.paid_on)).first()
    until = payment.paid_on if payment else clock.now().date()
    return msmed.statement(bill.total, trip.accepted_on, contract.credit_days if contract else None,
                           contract.written_agreement if contract else False, until, payment is not None,
                           operator.udyam_category, operator.udyam_date, k)


def statement_evidence(session: Session, trip: Trip, st: msmed.InterestStatement) -> int:
    bill = repo.bill_for_trip(session, trip.id)
    html = interest_statement_html({"st": st, "bill": bill, "trip": trip, "operator": session.get(Operator, trip.operator_id),
                                    "shipper": session.get(Shipper, trip.shipper_id), "prepared": clock.now().date()})
    return store_document(session, trip.id, html, f"s.16 interest statement, bill {bill.bill_no}", "interest_statement",
                          bill_id=bill.id, interest=st.interest)


def run_followup(session: Session, case: Case, k: Knowledge, gateway: SIEGateway, reply_class: str | None = None,
                 feedback: str | None = None, claim_interest: bool = False) -> Message | None:
    """claim_interest: the owner chose to claim s.16 interest now (any amount; the draft still needs approval)."""
    shipper = session.get(Shipper, case.shipper_id)
    operator = session.get(Operator, shipper.operator_id)
    trip = session.get(Trip, case.trip_id) if case.trip_id else None
    stage = "s16_interest_notice" if claim_interest else ladder.next_stage(case.stage, reply_class, k)
    if stage == "settled":
        case.status = "settled"
        repo.append_history(case, {"ts": clock.now().isoformat(), "event": "settled", "reply": reply_class})
        return None
    if stage == "owner":
        case.status = "owner"
        repo.open_review(session, f"case:{case.id}", "escalation", "ladder reached ODR: owner decides", case.trip_id)
        return None
    prof = profile(session, shipper)
    facts = {"payer": fact(shipper.name), "amount": fact(case.amount, "money"), "lr_no": fact(trip.lr_no if trip else "", "ref")}
    attachments: list[int] = []
    claim = None
    if claim_interest:
        claim, why = interest_claim(session, trip, k) if trip else (None, "the case has no trip")
        if claim is None:
            repo.open_review(session, f"case:{case.id}", "interest_not_claimable", why, case.trip_id)
            return None
        bill = repo.bill_for_trip(session, trip.id)
        facts.update(claim.facts())
        facts["bill_no"] = fact(bill.bill_no, "ref")
        case.amount = claim.interest
        facts["amount"] = fact(claim.interest if claim.paid else bill.total, "money")
        attachments.append(statement_evidence(session, trip, claim))
    elif trip and trip.accepted_on:
        from paytrail.billing.bill import contract_for

        contract = contract_for(session, trip)
        due = msmed.due_date(trip.accepted_on, contract.credit_days if contract else None,
                             contract.written_agreement if contract else False, k)
        facts["due_date"] = fact(due, "date")
        ok, _ = msmed.eligible(operator.udyam_category, operator.udyam_date, trip.accepted_on, k)
        if ok:
            interest, rate = msmed.interest(case.amount, due, clock.now().date(), k)
            minimum = int(k.value("msmed.tone_policy", "min_interest_inr_for_notice")) * 100
            if interest >= minimum:  # the automatic suggestion only; an owner's claim skips this
                facts["interest"] = fact(interest, "money")
                facts["interest_rate"] = fact(rate, "pct")
                facts["days_late"] = fact((clock.now().date() - due).days, "text")
    allowed_stages = {stage} if claim_interest else {stage, case.stage}
    if "interest" not in facts:
        allowed_stages.discard("s16_interest_notice")
        if stage == "s16_interest_notice":
            stage = "dispute_packet"
            allowed_stages.add(stage)

    def judge(sub: dict) -> list[str]:
        problems = []
        template = sub.get("message_template", "")
        if sub.get("stage") not in allowed_stages:
            problems.append(f"stage must be one of {sorted(allowed_stages)}")
        if claim_interest:
            missing = [p for p in CLAIM_PLACEHOLDERS if p not in template]
            if missing:
                problems.append(f"the interest notice must state {', '.join(missing)}")
        if ODR.search(template):
            problems.append("do not mention ODR or the facilitation council: only the owner can choose that step")
        problems.extend(draft_check.check(template, facts, k))
        return problems

    waive = ladder.suggest_waive(case.amount, prof, k)
    spec = AgentSpec(
        loop="followup", subject=f"case:{case.id}", system=prompts.system("followup.md", operator.name, ("legal_brief",)),
        task=(f"Case {case.id} with {shipper.name}. Payer's last reply class: {reply_class or 'none (date passed)'}. "
              f"Allowed stages: {sorted(allowed_stages)}. Suggested tone: {ladder.tone(stage, prof)}. "
              f"Waive suggested: {waive}. Fact keys: {sorted(facts)}. Language: {shipper.contact_language}."
              + (f" Owner feedback: {feedback}" if feedback else "")),
        tools=case_tools(session, case),
        submit=Tool("submit_followup", "Submit the follow-up message (goes to the owner).", FOLLOWUP, judge),
        mock_plan=[("get_case", {}), ("get_shipper_profile", {})],
        mock_policy=lambda _: {"stage": stage, "message_template": MOCK_PAID_LATE if claim and claim.paid else MOCK[stage],
                               "language": "en", "suggest_waive": False if claim_interest else waive, "owner_note": ""},
    )
    pii = PiiMap()
    result = run(session, spec, k, pii)
    if result.submission is None:
        repo.open_review(session, f"case:{case.id}", "agent_failed", f"follow-up agent: {result.stopped}", case.trip_id)
        return None
    case.stage = result.submission["stage"]
    # an interest claim is the owner's: no timer; he closes it (paid / waived) from the dashboard
    case.next_action_at = None if claim_interest else clock.now() + timedelta(days=7)
    repo.append_history(case, {"ts": clock.now().isoformat(), "event": f"{case.stage} drafted", "reply": reply_class})
    return create_draft(session, k, gateway, audience="shipper", to=shipper.contact_phone,
                        language=result.submission.get("language", shipper.contact_language),
                        template=result.submission["message_template"], facts=facts, loop="followup",
                        attachments=attachments,
                        trip_id=case.trip_id, case_id=case.id, agent_run_id=result.run_id, pii_reverse=pii.reverse)
