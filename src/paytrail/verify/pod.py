"""POD validity at delivery: stamp, signature, LR number readable and matching the trip,
remark captured and classified. Runs on every POD photo before the driver leaves."""

from __future__ import annotations

import re
import unicodedata

from paytrail.domain.enums import CheckOutcome
from paytrail.domain.models import Check, ReadResult
from paytrail.knowledge import Knowledge
from paytrail.verify.formats import normalize_ref

REMARK_PATTERNS = [
    ("under_protest", re.compile(r"under protest", re.I)),
    ("short", re.compile(r"\bshort\b|shortage|less|missing|कम|गायब", re.I)),
    ("torn", re.compile(r"\btorn\b|fata|फटा", re.I)),
    ("damaged", re.compile(r"damage", re.I)),
    ("wet", re.compile(r"\bwet\b|geela", re.I)),
]
NO_REMARK = re.compile(r"^\s*(nil|none|ok|-+|good condition|received in good condition)?\s*$", re.I)


UNITS = r"(?:bags?|boxes|cartons|pkgs?|packages|बोरी|बोरे|बैग|पेटी|डिब्बे)?"
QTY_BEFORE = re.compile(rf"(\d+)\s*{UNITS}\s*(?:short|less|missing|torn|damaged|कम|गायब)", re.I)
QTY_AFTER = re.compile(rf"(?:short|less|missing)\s*(?:by\s*)?(\d+)\s*{UNITS}", re.I)


def ascii_digits(text: str) -> str:
    """Kannada ೪, Devanagari ४ and other Unicode decimal digits -> 4."""
    return "".join(str(unicodedata.digit(ch)) if ch.isdigit() and not ch.isascii() else ch for ch in text)


def classifiable_remark(fields: dict[str, str]) -> str | None:
    """The MADLAD English of a non-English remark when there is one, else the remark itself."""
    return fields.get("remark_en") or fields.get("remark")


def remark_type(remark: str | None, original: str | None = None) -> str:
    """Classify the (English) remark; English and Hindi words in the original are understood directly."""
    if remark is None or NO_REMARK.match(remark):
        return "clean"
    for text in (remark, original):
        for name, pattern in REMARK_PATTERNS:
            if text and pattern.search(text):
                return name
    return "other"


def short_qty(remark: str | None, original: str | None = None) -> int | None:
    for text in (remark, original):
        if text:
            text = ascii_digits(text)
            m = QTY_BEFORE.search(text) or QTY_AFTER.search(text)
            if m:
                return int(m.group(1))
    return None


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
    english = classifiable_remark({n: f.value for n, f in read.fields.items()})
    kind = remark_type(english, remark)
    shown = f"'{remark}'" + (f" = '{english}'" if english != remark else "")
    checks.append(Check("doc.pod", CheckOutcome.INFO, f"remark: {kind}" + (f" ({shown})" if remark else ""),
                        value={"remark_type": kind, "short_qty": short_qty(english, remark), "remark": remark,
                               "remark_en": english}))
    return checks


def pod_outcome(checks: list[Check]) -> str:
    """pass | retake (driver can fix: stamp, signature, unreadable LR) | review (a person)."""
    if any(c.outcome == CheckOutcome.REVIEW for c in checks):
        return "review"
    if any(c.outcome == CheckOutcome.FAIL for c in checks):
        return "retake"
    return "pass"
