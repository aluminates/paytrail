"""Read-only views of the deduction playbook for tools and prompts."""

from __future__ import annotations

from typing import Any

from paytrail.knowledge import Knowledge


def tag_view(k: Knowledge, tag: str) -> dict[str, Any]:
    spec = k.tag(tag)
    return {
        "tag": tag,
        "family": spec.get("family"),
        "description": spec.get("description"),
        "checks": spec.get("checks"),
        "verdict_rules": spec.get("verdict_rules"),
        "legal_basis": [{"rule_id": r, "status": k.status(r), "section": k.citation(r)} for r in spec.get("legal_basis", [])],
        "reply_points": spec.get("reply_points", []),
        "note": spec.get("note"),
    }


def rule_view(k: Knowledge, rule_id: str) -> dict[str, Any]:
    rule = k.rule(rule_id)
    return {"rule_id": rule_id, "status": rule.get("status"), "section": rule.get("section"),
            "rule": rule.get("rule") or rule.get("conditions") or rule.get("text_secondary"),
            "use": rule.get("use") or rule.get("effect")}
