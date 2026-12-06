"""Money is integer paise everywhere. Rupee strings are produced only for display."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

Paise = int


def rupees(value: str | float | int | Decimal) -> Paise:
    """'4,600.50' / 4600.5 / 'Rs 4,600' -> 460050 paise."""
    if isinstance(value, str):
        cleaned = re.sub(r"(?i)rs\.?|inr|₹|,|\s", "", value)
        if not cleaned:
            raise ValueError(f"not an amount: {value!r}")
        value = Decimal(cleaned)
    amount = Decimal(str(value)) * 100
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def pct(base: Paise, rate: float) -> Paise:
    return int((Decimal(base) * Decimal(str(rate))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def round_to_rupee(amount: Paise) -> Paise:
    return int((Decimal(amount) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) * 100


def inr(amount: Paise, with_symbol: bool = True) -> str:
    """460050 -> '₹4,600.50'; 460000 -> '₹4,600' (Indian digit grouping)."""
    negative = amount < 0
    amount = abs(amount)
    whole, paise = divmod(amount, 100)
    digits = str(whole)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    text = digits if paise == 0 else f"{digits}.{paise:02d}"
    return ("-" if negative else "") + ("₹" if with_symbol else "") + text
