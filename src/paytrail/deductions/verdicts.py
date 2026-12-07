"""The agent picks among the verdicts the verifier allows; this module enforces that."""

from __future__ import annotations

from paytrail.domain.enums import Verdict
from paytrail.domain.models import AllowedVerdict, TagEvaluation
from paytrail.knowledge import Knowledge


def allowed_dicts(evaluation: TagEvaluation) -> list[dict]:
    return [{"verdict": a.verdict.value, "amount_paise": a.amount, "note": a.note} for a in evaluation.allowed]


def validate_choice(evaluation: TagEvaluation, chosen: str) -> AllowedVerdict | None:
    for allowed in evaluation.allowed:
        if allowed.verdict.value == chosen:
            return allowed
    return None


def needs_owner(evaluation: TagEvaluation, k: Knowledge) -> list[str]:
    reasons = []
    cap = int(k.agents["review"]["max_auto_contest_inr"]) * 100
    for allowed in evaluation.allowed:
        if allowed.verdict in (Verdict.CONTEST, Verdict.PARTIAL) and allowed.amount > cap:
            reasons.append("high_value")
    owner_if = k.tag(evaluation.tag).get("owner_review_if") or []
    if "always" in owner_if:
        reasons.append("playbook_owner_review")
    for rule_id in evaluation.legal_basis:
        if k.status(rule_id) == "judgement":
            reasons.append(f"judgement:{rule_id}")
    return sorted(set(reasons))
