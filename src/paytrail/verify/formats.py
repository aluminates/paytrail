"""Format checks: GSTIN (with checksum), PAN holder type, e-way bill number, vehicle number."""

from __future__ import annotations

import re

from paytrail.knowledge import Knowledge

GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        p = GSTIN_ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return GSTIN_ALPHABET[(36 - total % 36) % 36]


def gstin_valid(gstin: str | None, k: Knowledge) -> bool:
    if not gstin:
        return False
    gstin = gstin.strip().upper()
    regex = k.value("doc.gstin", "regex")
    return bool(re.fullmatch(regex, gstin)) and gstin_check_char(gstin[:14]) == gstin[14]


def make_gstin(state_code: str, pan: str, entity: str = "1") -> str:
    """Build a checksum-valid GSTIN (used by the synthetic data generator)."""
    first14 = f"{state_code}{pan}{entity}Z"
    return first14 + gstin_check_char(first14)


def pan_valid(pan: str | None, k: Knowledge) -> bool:
    return bool(pan) and bool(re.fullmatch(k.value("doc.pan", "regex"), pan.strip().upper()))


def pan_holder_type(pan: str, k: Knowledge) -> str:
    """4th character of the PAN (NOT the 5th): P individual, H HUF, F firm, C company..."""
    position = int(k.value("doc.pan", "holder_type_position"))
    return pan.strip().upper()[position - 1]


def pan_rate_class(pan: str, k: Knowledge) -> str:
    holder = pan_holder_type(pan, k)
    classes = k.value("tds.pan.holder_type", "rate_class")
    return "individual_huf" if holder in classes["individual_huf"] else "other"


def gstin_pan(gstin: str) -> str:
    return gstin.strip().upper()[2:12]


def eway_number_ok(number: str | None, k: Knowledge) -> bool:
    if not number:
        return False
    return bool(re.fullmatch(k.value("doc.eway_bill", "number_regex"), re.sub(r"\s", "", number)))


def normalize_vehicle(number: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


def normalize_ref(value: str | None) -> str:
    """LR / invoice numbers compare without spaces, hyphens, slashes, leading zeros or case."""
    cleaned = re.sub(r"[\s\-/.#:]", "", (value or "").upper())
    cleaned = re.sub(r"^(LRNO|LR|GRNO|GR|NO)", "", cleaned)
    return cleaned.lstrip("0") or cleaned
