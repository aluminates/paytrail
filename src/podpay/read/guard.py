"""Qwen3Guard on inbound text (prompt injection in a shipper reply, abuse) and on outbound
drafts (threats, abusive tone). Answers 'Safety: Safe|Unsafe|Controversial'."""

from __future__ import annotations

import re

from podpay.read.sie_client import SIEGateway

VERDICT = re.compile(r"Safety:\s*(Safe|Unsafe|Controversial)", re.I)
CATEGORIES = re.compile(r"Categories:\s*(.+)", re.I)


def check(gateway: SIEGateway, text: str) -> tuple[bool, str, list[str]]:
    """(safe, verdict, categories). No parseable verdict counts as not safe (goes to review)."""
    answer = gateway.guard(text)
    m = VERDICT.search(answer)
    if not m:
        return False, "Unparsed", []
    verdict = m.group(1).capitalize()
    cats = []
    if c := CATEGORIES.search(answer):
        cats = [x.strip() for x in c.group(1).split(",") if x.strip() and x.strip().lower() != "none"]
    return verdict == "Safe", verdict, cats
