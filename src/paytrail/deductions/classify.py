"""Two-step tagging of a remittance deduction line: SIE Decide picks the family from the reason
text, then a tag inside the family (except tds/shortage, where the evidence decides)."""

from __future__ import annotations

import re

from paytrail.read.decide import classify
from paytrail.read.sie_client import SIECallFailed, SIEGateway

EVIDENCE_DECIDES = {"tds", "shortage"}


def expand(reason_text: str, expansions: list[list[str]]) -> str:
    """Payer shorthand ("TDS @2% u/s 393") in words Decide reads reliably (deductions.yaml meta.reason_expansions)."""
    for pattern, replacement in expansions:
        reason_text = re.sub(pattern, replacement, reason_text, flags=re.IGNORECASE)
    return reason_text


def tag_line(gateway: SIEGateway, reason_text: str) -> tuple[str | None, str | None, float]:
    """(tag or None, family or None, confidence)."""
    k = gateway.k
    reason_text = expand(reason_text, k.playbook["meta"].get("reason_expansions", []))
    families = k.playbook["meta"]["families"]
    try:
        family, p_family, _ = classify(
            gateway, reason_text, "Which kind of deduction is this line on a freight payment advice?",
            {name: spec["description"] for name, spec in families.items()},
            {name: list(spec.get("keywords", [])) for name, spec in families.items()},
        )
    except SIECallFailed:
        return None, None, 0.0
    if family is None:
        return None, None, p_family
    if family in EVIDENCE_DECIDES:
        return None, family, p_family
    members = {tag: spec for tag, spec in k.tags.items() if spec.get("family") == family}
    if len(members) == 1:
        return next(iter(members)), family, p_family
    keywords = {tag: [w for words in (spec.get("signals") or {}).values() for w in (words or [])] for tag, spec in members.items()}
    try:
        # short criteria (knowledge/labels.yaml): live Decide allows ~256 tokens of questions and labels, and the
        # playbook descriptions of a big family (charges: 9 tags) exceed it, which failed every charges line
        labels = k.labels.get("tags", {})
        tag, p_tag, _ = classify(gateway, reason_text, f"Which {family} deduction is this?",
                                 {tag: labels.get(tag, spec["description"]) for tag, spec in members.items()}, keywords)
    except SIECallFailed:
        return None, family, p_family
    return tag, family, min(p_family, p_tag) if tag else p_family
