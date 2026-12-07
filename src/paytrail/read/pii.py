"""Mask personal data before anything reaches Claude; unmask only in the outbox.

pii-redact (SIE) finds spans; deterministic regexes for PAN, GSTIN and phone numbers always run
too, because a missed PAN in a prompt is worse than a redundant mask."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from paytrail.read.sie_client import PII_PATTERNS, SIEGateway

SHORT = {
    "permanent account number": "PAN",
    "tax identification number": "GSTIN",
    "phone number": "PHONE",
    "bank account number": "ACCOUNT",
    "person": "PERSON",
    "street address": "ADDRESS",
}
ALWAYS = ("permanent account number", "tax identification number", "phone number")


@dataclass
class PiiMap:
    forward: dict[str, str] = field(default_factory=dict)  # value -> token
    counts: dict[str, int] = field(default_factory=dict)

    def token(self, value: str, label: str) -> str:
        if value not in self.forward:
            kind = SHORT.get(label, "PII")
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.forward[value] = f"<{kind}_{self.counts[kind]}>"
        return self.forward[value]

    @property
    def reverse(self) -> dict[str, str]:
        return {t: v for v, t in self.forward.items()}


def mask(gateway: SIEGateway | None, text: str, pii_map: PiiMap, use_model: bool = False) -> str:
    spans: list[tuple[int, int, str]] = []
    for label in ALWAYS:
        for m in PII_PATTERNS[label].finditer(text):
            spans.append((m.start(), m.end(), label))
    if use_model and gateway is not None:
        for e in gateway.pii(text):
            if e.get("label") in SHORT and e.get("label") not in ("person", "street address"):
                spans.append((int(e["start"]), int(e["end"]), str(e["label"])))
    if not spans:
        return text
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    out, cursor = [], 0
    for start, end, label in spans:
        if start < cursor:
            continue
        out.append(text[cursor:start])
        out.append(pii_map.token(text[start:end], label))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def mask_obj(value, pii_map: PiiMap):
    """Mask every string inside a JSON-like structure (tool results)."""
    if isinstance(value, str):
        return mask(None, value, pii_map)
    if isinstance(value, dict):
        return {k: mask_obj(v, pii_map) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_obj(v, pii_map) for v in value]
    return value


def unmask(text: str, reverse: dict[str, str]) -> str:
    return re.sub(r"<[A-Z]+_\d+>", lambda m: reverse.get(m.group(0), m.group(0)), text)
