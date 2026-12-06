"""POD validity at delivery: stamp, signature, LR number readable and matching the trip,
remark captured and classified. Runs on every POD photo before the driver leaves."""

from __future__ import annotations

import re

from podpay.domain.enums import CheckOutcome
from podpay.domain.models import Check, ReadResult
from podpay.knowledge import Knowledge
from podpay.verify.formats import normalize_ref

REMARK_PATTERNS = [
    ("under_protest", re.compile(r"under protest", re.I)),
    ("short", re.compile(r"\bshort\b|shortage|less|कम", re.I)),
    ("torn", re.compile(r"\btorn\b|fata|फटा", re.I)),
    ("damaged", re.compile(r"damage", re.I)),
    ("wet", re.compile(r"\bwet\b|geela", re.I)),
]
NO_REMARK = re.compile(r"^\s*(nil|none|ok|-+|good condition|received in good condition)?\s*$", re.I)


def remark_type(remark: str | None) -> str:
    if remark is None or NO_REMARK.match(remark):
        return "clean"
    for name, pattern in REMARK_PATTERNS:
        if pattern.search(remark):
            return name
    return "other"


def short_qty(remark: str | None) -> int | None:
    if not remark:
        return None
    m = re.search(r"(\d+)\s*(?:bags?|boxes|cartons|pkgs?|packages)?\s*(?:short|torn|damaged)", remark, re.I)
    return int(m.group(1)) if m else None


def check_pod(read: ReadResult, trip_lr: str, k: Knowledge, min_conf: float, requires_stamp: bool) -> list[Check]:
    t = k.models["thresholds"]
    checks: list[Check] = []
    if read.ocr_confidence < min_conf:
        checks.append(Check("doc.pod", CheckOutcome.REVIEW, f"POD read with low confidence ({read.ocr_confidence:.2f})"))
    stamp = (read.stamp_score or 0) >= t["min_stamp_score"]
    sign = (read.signature_score or 0) >= t["min_signature_score"]
    if requires_stamp:
        checks.append(Check("doc.pod", CheckOutcome.PASS if stamp else CheckOutcome.FAIL,
                            "consignee stamp present" if stamp else "no consignee stamp visible", value=stamp))
    checks.append(Check("doc.pod", CheckOutcome.PASS if sign else CheckOutcome.FAIL,
                        "receiver signature present" if sign else "no receiver signature visible", value=sign))
    lr = read.get("lr_no")
    if not lr:
        checks.append(Check("doc.pod", CheckOutcome.FAIL, "LR number not readable on the POD"))
    elif normalize_ref(lr) != normalize_ref(trip_lr):
        checks.append(Check("doc.pod", CheckOutcome.REVIEW, f"POD LR number {lr} does not match the trip's LR {trip_lr}",
                            value={"pod_lr": lr, "trip_lr": trip_lr}))
    else:
        checks.append(Check("doc.pod", CheckOutcome.PASS, "LR number matches the trip", value=lr))
    remark = read.get("remark")
    kind = remark_type(remark)
    checks.append(Check("doc.pod", CheckOutcome.INFO, f"remark: {kind}" + (f" ('{remark}')" if remark else ""),
                        value={"remark_type": kind, "short_qty": short_qty(remark), "remark": remark}))
    return checks


def pod_outcome(checks: list[Check]) -> str:
    """pass | retake (driver can fix: stamp, signature, unreadable LR) | review (a person)."""
    if any(c.outcome == CheckOutcome.REVIEW for c in checks):
        return "review"
    if any(c.outcome == CheckOutcome.FAIL for c in checks):
        return "retake"
    return "pass"
