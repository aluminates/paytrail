"""Follow-up loop: the next rung of the escalation ladder after a reply, or when a date passes."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from podpay.agents import prompts
from podpay.agents.runtime import AgentSpec, Tool, run
from podpay.agents.schemas import FOLLOWUP
from podpay.agents.tools import case_tools
from podpay.db import repositories as repo
from podpay.db.models import Case, Message, Operator, Shipper, Trip
from podpay.domain import clock
from podpay.knowledge import Knowledge
from podpay.outbox.outbox import create_draft
from podpay.read.pii import PiiMap
from podpay.read.sie_client import SIEGateway
from podpay.relationship import ladder
from podpay.relationship.profile import profile
from podpay.verify import draft_check, msmed
from podpay.verify.draft_check import fact

MOCK = {
    "polite_nudge": "Dear {{fact:payer}} team, a gentle reminder that {{fact:amount}} for LR {{fact:lr_no}} is still open. "
                    "Please let us know when it will be released. Thank you.",
    "statement_of_account": "Dear {{fact:payer}} team, as per our agreed terms the amount of {{fact:amount}} for LR {{fact:lr_no}} "
                            "was due on {{fact:due_date}} under {{rule:msmed.payment_period}}. Please arrange payment.",
    "dispute_packet": "Dear {{fact:payer}} team, we are re-sending the evidence for {{fact:amount}} on LR {{fact:lr_no}}. "
                      "Please review and release the amount.",
    "s16_interest_notice": "Dear {{fact:payer}} team, {{fact:amount}} for LR {{fact:lr_no}} has been overdue since "
                           "{{fact:due_date}}. Under {{rule:msmed.interest}} interest of {{fact:interest}} has accrued. "
                           "Under {{rule:msmed.buyer_tax_disallowance}} the amount is not deductible for you until paid.",
}


def run_followup(session: Session, case: Case, k: Knowledge, gateway: SIEGateway, reply_class: str | None = None,
                 feedback: str | None = None) -> Message | None:
    shipper = session.get(Shipper, case.shipper_id)
    operator = session.get(Operator, shipper.operator_id)
    trip = session.get(Trip, case.trip_id) if case.trip_id else None
    stage = ladder.next_stage(case.stage, reply_class, k)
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
    if trip and trip.accepted_on:
        from podpay.billing.bill import contract_for

        contract = contract_for(session, trip)
        due = msmed.due_date(trip.accepted_on, contract.credit_days if contract else None,
                             contract.written_agreement if contract else False, k)
        facts["due_date"] = fact(due, "date")
        ok, _ = msmed.eligible(operator.udyam_category, operator.udyam_date, trip.accepted_on, k)
        if ok:
            interest, rate = msmed.interest(case.amount, due, clock.now().date(), k)
            minimum = int(k.value("msmed.tone_policy", "min_interest_inr_for_notice")) * 100
            if interest >= minimum:
                facts["interest"] = fact(interest, "money")
                facts["interest_rate"] = fact(rate, "pct")
    allowed_stages = {stage, case.stage}
    if "interest" not in facts:
        allowed_stages.discard("s16_interest_notice")
        if stage == "s16_interest_notice":
            stage = "dispute_packet"
            allowed_stages.add(stage)

    def judge(sub: dict) -> list[str]:
        problems = []
        if sub.get("stage") not in allowed_stages:
            problems.append(f"stage must be one of {sorted(allowed_stages)}")
        problems.extend(draft_check.check(sub.get("message_template", ""), facts, k))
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
        mock_policy=lambda _: {"stage": stage, "message_template": MOCK[stage], "language": "en",
                               "suggest_waive": waive, "owner_note": ""},
    )
    pii = PiiMap()
    result = run(session, spec, k, pii)
    if result.submission is None:
        repo.open_review(session, f"case:{case.id}", "agent_failed", f"follow-up agent: {result.stopped}", case.trip_id)
        return None
    case.stage = result.submission["stage"]
    case.next_action_at = clock.now() + timedelta(days=7)
    repo.append_history(case, {"ts": clock.now().isoformat(), "event": f"{case.stage} drafted", "reply": reply_class})
    return create_draft(session, k, gateway, audience="shipper", to=shipper.contact_phone,
                        language=result.submission.get("language", shipper.contact_language),
                        template=result.submission["message_template"], facts=facts, loop="followup",
                        trip_id=case.trip_id, case_id=case.id, agent_run_id=result.run_id, pii_reverse=pii.reverse)
