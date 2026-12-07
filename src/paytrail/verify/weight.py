"""Weight tolerance: delivered vs dispatched within the contract (or industry default) %."""

from __future__ import annotations

from paytrail.knowledge import Knowledge


def tolerance_pct(contract_pct: float | None, industry: str, k: Knowledge) -> float | None:
    if contract_pct is not None:
        return float(contract_pct)
    defaults = k.tag("SHORTAGE_WITHIN_TOLERANCE").get("default_tolerance_pct", {})
    value = defaults.get(industry)
    return float(value) if value is not None else None


def shortage_pct(dispatched_kg: int, delivered_kg: int) -> float:
    if dispatched_kg <= 0:
        return 0.0
    return abs(dispatched_kg - delivered_kg) / dispatched_kg * 100


def within(dispatched_kg: int, delivered_kg: int, tol_pct: float | None) -> bool | None:
    if tol_pct is None:
        return None
    return shortage_pct(dispatched_kg, delivered_kg) <= tol_pct + 1e-9
