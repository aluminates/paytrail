"""Parse a payment advice (OCR text, an email body or a CSV export) into header + deduction lines.

Handles the common SAP-style shape:
  Payer: ... / Payment Date: ... / UTR: ... / Bill No: ... / LR No: ... / Gross: ... / Net Paid: ...
  D1 | <reason> | <amount>          or   D2 | <reason> | LR 4410 | <amount>
Real formats vary by payer; unknown shapes go to the clerk (review) rather than being guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from paytrail.domain.dates import parse_date
from paytrail.domain.money import rupees
from paytrail.read.sie_client import labelled_value

LINE = re.compile(r"^\s*(D\d+)\s*\|\s*(.+?)\s*\|\s*(?:Rs\.?|INR|₹)?\s*([\d,]+(?:\.\d{1,2})?)\s*$", re.I)


@dataclass
class ParsedRemittance:
    payer: str | None = None
    payment_date: str | None = None
    utr: str | None = None
    bill_no: str | None = None
    lr_no: str | None = None
    gross: int | None = None
    net: int | None = None
    lines: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def parse(text: str) -> ParsedRemittance:
    out = ParsedRemittance()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = LINE.match(line)
        if m:
            ref, middle, amount = m.groups()
            parts = [p.strip() for p in middle.split("|")]
            reason = parts[0]
            lr_ref = None
            for p in parts[1:]:
                mm = re.search(r"LR\s*[-:#]?\s*(\S+)", p, re.I)
                if mm:
                    lr_ref = mm.group(1)
                else:
                    reason += f" | {p}"
            out.lines.append({"line_ref": ref.upper(), "reason": reason, "amount": rupees(amount), "lr_ref": lr_ref})
            continue
        for name, labels in (("payer", ["payer"]), ("payment_date", ["payment date", "value date"]), ("utr", ["utr"]),
                             ("bill_no", ["bill no", "invoice no", "reference"]), ("lr_no", ["lr no"]),
                             ("gross", ["gross"]), ("net", ["net paid", "net amount"])):
            value = labelled_value(line, labels)
            if value and getattr(out, name) is None:
                if name in ("gross", "net"):
                    try:
                        setattr(out, name, rupees(value))
                    except Exception:
                        out.problems.append(f"{name} not a number: {value}")
                else:
                    setattr(out, name, value)
    if out.gross is not None and out.net is not None:
        total = sum(line["amount"] for line in out.lines)
        if abs(out.gross - out.net - total) > 100:
            out.problems.append(f"deductions {total} do not add up to gross {out.gross} minus net {out.net}")
    if not parse_date(out.payment_date):
        out.problems.append("payment date not read")
    return out
