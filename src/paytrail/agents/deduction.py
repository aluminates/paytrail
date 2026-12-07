"""Loop 3: investigate every deduction on a short payment and draft one reply with evidence."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from paytrail.agents import prompts
from paytrail.agents.runtime import AgentSpec, Tool, run
from paytrail.agents.schemas import DEDUCTION_REPLY
from paytrail.agents.tools import declaration_evidence, deduction_tools, evidence_ids_for_trip, knowledge_tools, trip_tools
from paytrail.db import repositories as repo
from paytrail.db.models import Case, Deduction, Message, Operator, Remittance, Shipper, Trip
from paytrail.domain import clock
from paytrail.domain.enums import Verdict
from paytrail.knowledge import Knowledge
from paytrail.outbox.outbox import create_draft
from paytrail.read.pii import PiiMap
from paytrail.read.sie_client import SIEGateway
from paytrail.verify import draft_check
from paytrail.verify.tds import tax_year

LABEL = {"tds": "TDS deducted", "shortage": "Shortage or damage deduction", "time": "Penalty for time",
         "charges": "Charges deducted", "gst": "GST withheld", "documents": "Payment held for documents",
         "misc": "Adjustment", "receivable": "Interest"}
REPLY_VERDICTS = {Verdict.CONTEST.value, Verdict.PARTIAL.value, Verdict.FOLLOW_UP.value}


def line_facts(deductions: list[Deduction]) -> dict[str, dict[str, Any]]:
    facts: dict[str, dict[str, Any]] = {}
    for d in deductions:
        for key, value in (d.facts or {}).items():
            if key in ("lr_no", "bill_no", "payer", "payment_date"):
                facts.setdefault(key, value)
            facts[f"{d.line_ref}.{key}"] = value
    return facts


def _mock_policy(deductions: list[Deduction], k: Knowledge, attach: list[int]):
    def policy(_: dict) -> dict:
        lines, parts = [], []
        for d in deductions:
            allowed = d.allowed or [{"verdict": "review"}]
            verdict = allowed[0]["verdict"]
            lines.append({"line_ref": d.line_ref, "verdict": verdict, "why": f"first allowed verdict for {d.tag}"})
            if verdict in REPLY_VERDICTS:
                family = k.tag(d.tag).get("family", "misc")
                cite = ""
                for rule_id in d.rule_ids or []:
                    status = k.status(rule_id)
                    if status in ("primary", "secondary"):
                        cite = f" Basis: {{{{rule:{rule_id}}}}}."
                        break
                    if status == "background":
                        cite = f" Basis: {{{{rule:{rule_id}}}}} {{{{note:verify}}}}."
                        break
                if d.tag == "TDS_NOT_IN_168":  # tds.remedy.sequence R3
                    ref = d.line_ref
                    parts.append(f"- TDS of {{{{fact:{ref}.contest_amount}}}} deducted from our payments is not reflected in "
                                 f"{{{{fact:{ref}.statement_form}}}}. Please file or correct your "
                                 f"{{{{fact:{ref}.tds_statement_form}}}} and issue {{{{fact:{ref}.certificate_form}}}}; "
                                 f"we cannot claim the credit until it is reported.{cite}")
                elif d.tag == "GST_WITHHELD_PENDING_FILING" and verdict == Verdict.FOLLOW_UP.value:
                    parts.append(f"- GST of {{{{fact:{d.line_ref}.contest_amount}}}} is held until our invoice shows in "
                                 f"your GST return data. We are filing our return now; please release the GST as soon "
                                 f"as it appears.{cite}")
                else:
                    parts.append(f"- {LABEL.get(family, 'Deduction')}: we request "
                                 f"{{{{fact:{d.line_ref}.contest_amount}}}}.{cite}")
        contested = any(line["verdict"] in (Verdict.CONTEST.value, Verdict.PARTIAL.value) for line in lines)
        body = ("Dear {{fact:payer}} accounts team,\nThank you for the payment against bill {{fact:bill_no}} "
                "(LR {{fact:lr_no}}). " + ("The following deductions are not payable:\n" if contested
                                           else "Please look into the following:\n") + "\n".join(parts) +
                ("\nThe supporting documents are attached. Please release the amounts with your next payment."
                 if contested else "\nThe supporting documents are attached."))
        return {"lines": lines, "reply_template": body, "language": "en", "attachments": attach,
                "owner_note": "Drafted by the scripted agent (LLM_MODE=mock)."}

    return policy


def run_deduction(session: Session, remittance: Remittance, deductions: list[Deduction], k: Knowledge,
                  gateway: SIEGateway, feedback: str | None = None) -> Message | None:
    shipper = session.get(Shipper, remittance.shipper_id)
    operator = session.get(Operator, shipper.operator_id)
    trip = session.get(Trip, deductions[0].trip_id) if deductions[0].trip_id else None
    by_ref = {d.line_ref: d for d in deductions}
    facts = line_facts(deductions)
    allowed_ids = evidence_ids_for_trip(session, trip.id if trip else None)
    decl_ev = declaration_evidence(session, operator.id, shipper.id, tax_year(remittance.payment_date))
    if decl_ev:
        allowed_ids.add(decl_ev)
    ev_map = repo.evidence_map(session, trip.id) if trip else {}
    default_attach = [ev_map[r] for r in ("pod_image", "gate_pass_image", "weighbridge_image") if r in ev_map]
    if decl_ev and any(k.tag(d.tag).get("family") == "tds" for d in deductions):
        default_attach.append(decl_ev)
    form168 = repo.compliance(session, operator.id, "form_168")
    if form168 and form168.evidence_id and any(d.tag == "TDS_NOT_IN_168" for d in deductions):
        allowed_ids.add(form168.evidence_id)  # the statement itself is the evidence
        default_attach.append(form168.evidence_id)

    def judge(sub: dict) -> list[str]:
        problems = []
        seen = set()
        for line in sub.get("lines", []):
            d = by_ref.get(line.get("line_ref"))
            if d is None:
                problems.append(f"unknown line {line.get('line_ref')}")
                continue
            seen.add(d.line_ref)
            options = {a["verdict"] for a in d.allowed or []}
            if line.get("verdict") not in options:
                problems.append(f"{d.line_ref}: verdict '{line.get('verdict')}' is not allowed (allowed: {sorted(options)})")
            if line.get("verdict") in REPLY_VERDICTS and f"{d.line_ref}.contest_amount" not in sub.get("reply_template", ""):
                problems.append(f"{d.line_ref}: the reply must state {{{{fact:{d.line_ref}.contest_amount}}}}")
        missing = set(by_ref) - seen
        if missing:
            problems.append(f"no verdict for lines {sorted(missing)}")
        problems.extend(draft_check.check(sub.get("reply_template", ""), facts, k))
        bad = [a for a in sub.get("attachments", []) if a not in allowed_ids]
        if bad:
            problems.append(f"attachments {bad} are not evidence of this trip")
        return problems

    tools = deduction_tools(session, k, gateway, deductions) + knowledge_tools(k)
    if trip:
        tools += trip_tools(session, trip)
    task = (f"Payer {shipper.name} paid short on {remittance.payment_date} (UTR on file). Lines to resolve: "
            f"{', '.join(by_ref)}. Payer contact language: {shipper.contact_language}. "
            f"Shared fact keys: lr_no, bill_no, payer, payment_date." + (f" Owner feedback: {feedback}" if feedback else ""))
    spec = AgentSpec(
        loop="deduction", subject=f"remittance:{remittance.id}",
        system=prompts.system("deduction.md", operator.name, ("legal_brief", "glossary")), task=task, tools=tools,
        submit=Tool("submit_deduction_reply", "Submit verdicts and one reply to the payer (goes to the owner for approval).",
                    DEDUCTION_REPLY, judge),
        mock_plan=[("get_deduction", {"line_ref": ref}) for ref in by_ref] + ([("get_evidence", {})] if trip else []),
        mock_policy=_mock_policy(deductions, k, default_attach),
    )
    pii = PiiMap()
    result = run(session, spec, k, pii)
    if result.submission is None:
        repo.open_review(session, f"remittance:{remittance.id}", "agent_failed", f"deduction agent: {result.stopped}",
                         trip.id if trip else None)
        return None
    contested: list[Deduction] = []
    for line in result.submission["lines"]:
        d = by_ref[line["line_ref"]]
        chosen = next(a for a in d.allowed if a["verdict"] == line["verdict"])
        d.verdict = line["verdict"]
        d.contest_amount = int(chosen.get("amount_paise", 0)) if d.verdict in REPLY_VERDICTS else 0
        if d.verdict == Verdict.REVIEW.value:
            repo.open_review(session, f"deduction:{d.id}", "deduction_review", f"{d.tag}: {line.get('why', '')}",
                             trip.id if trip else None)
        if d.verdict in REPLY_VERDICTS:
            contested.append(d)
    if not contested:
        return None
    case = Case(shipper_id=shipper.id, trip_id=trip.id if trip else None, deduction_ids=[d.id for d in contested],
                amount=sum(d.contest_amount for d in contested), stage="dispute_packet",
                next_action_at=clock.now() + timedelta(days=7),
                history=[{"ts": clock.now().isoformat(), "event": "dispute_packet drafted"}])
    session.add(case)
    session.flush()
    note = result.submission.get("owner_note") or ""
    if note:
        repo.append_history(case, {"ts": clock.now().isoformat(), "owner_note": note})
    return create_draft(session, k, gateway, audience="shipper", to=shipper.contact_phone,
                        language=result.submission.get("language", shipper.contact_language),
                        template=result.submission["reply_template"], facts=facts, loop="deduction",
                        attachments=result.submission.get("attachments", []), trip_id=trip.id if trip else None,
                        case_id=case.id, agent_run_id=result.run_id, pii_reverse=pii.reverse)
