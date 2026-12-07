"""Qwen3Guard on inbound text (prompt injection in a shipper reply, abuse) and on outbound
drafts (threats, abusive tone). Answers 'Safety: Safe|Unsafe|Controversial'."""

from __future__ import annotations

import re

from paytrail.read.sie_client import SIEGateway

VERDICT = re.compile(r"Safety:\s*(Safe|Unsafe|Controversial)", re.I)
CATEGORIES = re.compile(r"Categories:\s*(.+)", re.I)


def check(gateway: SIEGateway, text: str, context: str | None = None) -> tuple[bool, str, list[str]]:
    """(safe, verdict, categories). No parseable verdict counts as not safe (goes to review).
    context: for an outbound draft, the situation it answers (the draft is moderated as the assistant turn)."""
    answer = gateway.guard(text, context)
    m = VERDICT.search(answer)
    if not m:
        return False, "Unparsed", []
    verdict = m.group(1).capitalize()
    cats = []
    if c := CATEGORIES.search(answer):
        cats = [x.strip() for x in c.group(1).split(",") if x.strip() and x.strip().lower() != "none"]
    return verdict == "Safe", verdict, cats


def outbound_context(k, loop: str) -> str:
    contexts = k.agents["guard"]["outbound_context"]
    return str(contexts.get(loop) or contexts["default"]).strip()


def outbound_action(k, verdict: str) -> str:
    """pass | warn | block for an outbound draft. Unparsed (or unknown) verdicts block."""
    return str(k.agents["guard"]["outbound_policy"].get(verdict, "block"))


def warning(k, verdict: str, categories: list[str]) -> dict:
    notes = k.agents["guard"]["warning_notes"]
    text = " ".join(dict.fromkeys(notes.get(c, notes["default"]) for c in categories)) or notes["default"]
    return {"verdict": verdict, "categories": categories, "note": text}
