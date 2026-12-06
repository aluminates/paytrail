"""Two-step tagging of a remittance deduction line: SIE Decide picks the family from the reason
text, then a tag inside the family (except tds/shortage, where the evidence decides)."""

from __future__ import annotations

from podpay.read.decide import classify
from podpay.read.sie_client import SIECallFailed, SIEGateway

EVIDENCE_DECIDES = {"tds", "shortage"}


def tag_line(gateway: SIEGateway, reason_text: str) -> tuple[str | None, str | None, float]:
    """(tag or None, family or None, confidence)."""
    k = gateway.k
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
        tag, p_tag, _ = classify(gateway, reason_text, f"Which {family} deduction is this?",
                                 {tag: spec["description"] for tag, spec in members.items()}, keywords)
    except SIECallFailed:
        return None, family, p_family
    return tag, family, min(p_family, p_tag) if tag else p_family
