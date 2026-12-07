"""The draft checker: Claude writes templates, never numbers.

A draft may contain:
  {{fact:<key>}}   a value from the evidence store / verifier (amount, date, LR number...)
  {{rule:<id>}}    a rule from knowledge/ (rendered as its section citation)
  {{note:verify}}  renders "(subject to verification)"; REQUIRED after a background rule
  <PAN_1> etc.     masked PII, unmasked only in the outbox

Any digit outside these (in any script: ASCII, Devanagari, Kannada) blocks the draft, as does an
unknown fact or rule, a judgement rule, or a background rule without {{note:verify}}.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from paytrail.domain.money import inr
from paytrail.knowledge import Knowledge, KnowledgeError

PLACEHOLDER = re.compile(r"\{\{\s*(fact|rule|note)\s*:\s*([A-Za-z0-9_.\-]+)\s*\}\}")
PII_TOKEN = re.compile(r"<[A-Z]+_\d+>")
DIGIT = re.compile(r"\d", re.UNICODE)
VERIFY_NOTE = "(subject to verification)"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def fact(value: Any, kind: str = "text", evidence_id: int | None = None) -> dict[str, Any]:
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    return {"value": value, "kind": kind, "evidence_id": evidence_id}


def format_fact(f: dict[str, Any]) -> str:
    value, kind = f["value"], f.get("kind", "text")
    if kind == "money":
        return inr(int(value))
    if kind == "date":
        d = date.fromisoformat(str(value)[:10])
        return f"{d.day} {MONTHS[d.month - 1]} {d.year}"
    if kind == "pct":
        return f"{float(value) * 100:g}%"
    if kind == "hours":
        return f"{float(value):g} hours"
    return str(value)


def check(template: str, facts: dict[str, dict[str, Any]], k: Knowledge) -> list[str]:
    problems: list[str] = []
    spans = list(PLACEHOLDER.finditer(template))
    for i, m in enumerate(spans):
        kind, key = m.group(1), m.group(2)
        if kind == "fact" and key not in facts:
            problems.append(f"unknown fact '{key}': only facts from the evidence store may be cited")
        elif kind == "rule":
            try:
                status = k.status(key)
            except KnowledgeError:
                problems.append(f"unknown rule '{key}'")
                continue
            if status == "judgement":
                problems.append(f"rule '{key}' is a judgement call: it goes to the owner, not into a draft")
            elif status == "background":
                following = spans[i + 1] if i + 1 < len(spans) else None
                if not (following and following.group(1) == "note" and following.group(2) == "verify"):
                    problems.append(f"rule '{key}' is unverified (background): add {{{{note:verify}}}} right after it")
        elif kind == "note" and key != "verify":
            problems.append(f"unknown note '{key}'")
    stripped = PII_TOKEN.sub("", PLACEHOLDER.sub("", template))
    digits = DIGIT.findall(stripped)
    if digits:
        sample = re.findall(r"\S*\d\S*", stripped)[:3]
        problems.append(f"numbers written directly in the draft ({', '.join(sample)}): use {{{{fact:...}}}}")
    if len(template) > 2000:
        problems.append("draft longer than 2,000 characters")
    return problems


def render(template: str, facts: dict[str, dict[str, Any]], k: Knowledge) -> str:
    def sub(m: re.Match[str]) -> str:
        kind, key = m.group(1), m.group(2)
        if kind == "fact":
            return format_fact(facts[key])
        if kind == "rule":
            return citation(key, k)
        return VERIFY_NOTE

    return PLACEHOLDER.sub(sub, template)


ACTS = {"tds.": "Income-tax Act, 2025", "carriage.": "Carriage by Road Act, 2007"}


def citation(rule_id: str, k: Knowledge) -> str:
    rule = k.rule(rule_id)
    section = str(rule.get("section") or rule.get("rule", rule_id)[:80])
    act = next((name for prefix, name in ACTS.items() if rule_id.startswith(prefix)), None)
    if act and section.startswith("s.") and "Act" not in section:
        return f"{section} of the {act}"
    return section


def amounts_used(template: str, facts: dict[str, dict[str, Any]]) -> list[int]:
    return [int(facts[m.group(2)]["value"]) for m in PLACEHOLDER.finditer(template)
            if m.group(1) == "fact" and m.group(2) in facts and facts[m.group(2)].get("kind") == "money"]
