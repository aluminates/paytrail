"""Read-only tools Claude can call. Each returns data from the evidence store, the verifier or
SIE Decide. None writes, sends or computes a money amount on Claude's behalf beyond what the
verifier already computed."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db import repositories as repo
from paytrail.db.models import Case, CheckResult, Deduction, Evidence, Shipper, Trip
from paytrail.deductions import context as dctx
from paytrail.deductions.playbook import rule_view, tag_view
from paytrail.deductions.verdicts import allowed_dicts
from paytrail.knowledge import Knowledge
from paytrail.read.decide import deduction_tag
from paytrail.read.sie_client import SIEGateway
from paytrail.relationship.profile import profile
from paytrail.agents.runtime import Tool
from paytrail.verify import engine

OBJ = {"type": "object", "properties": {}, "additionalProperties": False}


def _trip_summary(session: Session, trip: Trip) -> dict[str, Any]:
    shipper = session.get(Shipper, trip.shipper_id)
    return {"trip": trip.code, "lr_no": trip.lr_no, "route": trip.route, "vehicle_no": trip.vehicle_no,
            "goods": trip.goods, "packages": trip.packages, "state": trip.state, "pod_retakes": trip.pod_retakes,
            "shipper": shipper.name, "shipper_contact": shipper.contact_name,
            "shipper_language": shipper.contact_language}


def trip_tools(session: Session, trip: Trip) -> list[Tool]:
    def get_trip(_: dict) -> Any:
        return _trip_summary(session, trip)

    def get_evidence(args: dict) -> Any:
        rows = session.scalars(select(Evidence).where(Evidence.trip_id == trip.id).order_by(Evidence.ts)).all()
        kind = args.get("source")
        return [{"evidence_id": e.id, "source": e.source, "role": (e.data or {}).get("role"), "ts": e.ts,
                 "quoted_text": e.quoted_text[:300]} for e in rows if not kind or e.source == kind]

    def get_check_results(_: dict) -> Any:
        rows = session.scalars(select(CheckResult).where(CheckResult.subject == f"trip:{trip.id}")
                               .order_by(CheckResult.id.desc())).all()[:20]
        return [{"rule_id": r.rule_id, "outcome": r.outcome, "detail": r.detail} for r in rows]

    return [
        Tool("get_trip", "The trip: LR number, route, vehicle, goods, state, shipper and contact language.", OBJ, get_trip),
        Tool("get_evidence", "Evidence for this trip (photos, voice notes, messages, gate passes) with ids you can attach.",
             {"type": "object", "properties": {"source": {"type": "string", "description": "optional filter, e.g. photo, voice_note"}}},
             get_evidence),
        Tool("get_check_results", "The verifier's latest check results for this trip (POD, documents, detention).", OBJ,
             get_check_results),
    ]


def knowledge_tools(k: Knowledge) -> list[Tool]:
    def get_playbook(args: dict) -> Any:
        return tag_view(k, args["tag"])

    def get_rule(args: dict) -> Any:
        return rule_view(k, args["rule_id"])

    return [
        Tool("get_playbook", "The deduction playbook entry for a tag: checks, verdict rules, legal basis, reply points.",
             {"type": "object", "properties": {"tag": {"type": "string"}}, "required": ["tag"]}, get_playbook),
        Tool("get_rule", "A tax or legal rule from the knowledge base by id, with its status (primary, secondary, background, judgement).",
             {"type": "object", "properties": {"rule_id": {"type": "string"}}, "required": ["rule_id"]}, get_rule),
    ]


def deduction_tools(session: Session, k: Knowledge, gateway: SIEGateway, deductions: list[Deduction]) -> list[Tool]:
    by_ref = {d.line_ref: d for d in deductions}

    def get_deduction(args: dict) -> Any:
        d = by_ref[args["line_ref"]]
        return {"line_ref": d.line_ref, "reason_text": d.reason_text, "amount_paise": d.amount, "tag": d.tag,
                "tag_confidence": d.tag_confidence, "allowed_verdicts": d.allowed, "facts": sorted((d.facts or {}).keys()),
                "fact_values": {key: v.get("value") for key, v in (d.facts or {}).items()}, "legal_basis": d.rule_ids}

    def run_checks(args: dict) -> Any:
        d = by_ref[args["line_ref"]]
        tag = args.get("tag") or d.tag
        ctx = dctx.build(session, d, k)
        ev = engine.evaluate(tag, ctx, k)
        return {"tag": tag, "checks": [{"rule_id": c.rule_id, "outcome": c.outcome.value, "detail": c.detail} for c in ev.checks],
                "allowed_verdicts": allowed_dicts(ev)}

    def classify_reason(args: dict) -> Any:
        tag, p, probs = deduction_tag(gateway, args["text"])
        top = sorted(probs.items(), key=lambda kv: -kv[1])[:3]
        return {"tag": tag, "confidence": round(p, 3), "top": top}

    def get_shipper_profile(_: dict) -> Any:
        shipper = session.get(Shipper, deductions[0].remittance.shipper_id)
        return profile(session, shipper)

    return [
        Tool("get_deduction", "One remittance deduction line: reason, amount, tag, the verdicts the verifier allows, and the fact keys you may cite.",
             {"type": "object", "properties": {"line_ref": {"type": "string"}}, "required": ["line_ref"]}, get_deduction),
        Tool("run_checks", "Run the verifier's checks for a line under its tag (or another tag you think fits). Returns checks and allowed verdicts.",
             {"type": "object", "properties": {"line_ref": {"type": "string"}, "tag": {"type": "string"}}, "required": ["line_ref"]}, run_checks),
        Tool("classify_reason", "SIE Decide: classify a deduction reason text into a playbook tag with probabilities.",
             {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}, classify_reason),
        Tool("get_shipper_profile", "The payer's relationship profile: days to pay, dispute rate, waivers, importance, language.",
             OBJ, get_shipper_profile),
    ]


def case_tools(session: Session, case: Case) -> list[Tool]:
    def get_case(_: dict) -> Any:
        return {"case_id": case.id, "stage": case.stage, "status": case.status, "amount_paise": case.amount,
                "history": case.history[-6:], "deduction_ids": case.deduction_ids}

    def get_shipper_profile(_: dict) -> Any:
        return profile(session, session.get(Shipper, case.shipper_id))

    return [Tool("get_case", "The dispute case: current ladder stage, amount, recent history (replies and messages).", OBJ, get_case),
            Tool("get_shipper_profile", "The payer's relationship profile.", OBJ, get_shipper_profile)]


def evidence_ids_for_trip(session: Session, trip_id: int | None) -> set[int]:
    if trip_id is None:
        return set()
    return set(session.scalars(select(Evidence.id).where(Evidence.trip_id == trip_id)).all())


def declaration_evidence(session: Session, operator_id: int, shipper_id: int, tax_year: str) -> int | None:
    decl = repo.declaration_for(session, operator_id, shipper_id, tax_year)
    return decl.get("evidence_id") if decl else None
