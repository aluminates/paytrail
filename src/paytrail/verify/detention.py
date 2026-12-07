"""Detention: hours = release - arrival - free time, where arrival and release are each
bracketed by at least two INDEPENDENT timestamps (driver voice note, WhatsApp text, gate pass,
weighbridge slip, POD signature time). FASTag never brackets the wait (it only sees toll
plazas); it can corroborate the arrival window."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from paytrail.domain.clock import aware
from paytrail.domain.enums import CheckOutcome
from paytrail.domain.models import Check
from paytrail.domain.money import Paise

ARRIVAL = {"reached", "gate_in"}
RELEASE = {"released", "gate_out", "pod_signed"}
AGREE_WINDOW = timedelta(minutes=90)
FASTAG_WINDOW = timedelta(hours=6)


@dataclass
class DetentionResult:
    claimable: bool
    goodwill: bool = False
    hours: float = 0.0
    days: int = 0
    amount: Paise = 0
    arrival: datetime | None = None
    release: datetime | None = None
    evidence_ids: list[int] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)


def _bracket(events: list[dict], types: set[str], prefer_late: bool) -> tuple[datetime | None, list[dict]]:
    """Find a cluster of >=2 distinct sources within AGREE_WINDOW. Conservative time:
    the latest arrival / the earliest release of the agreeing events."""
    candidates = sorted((e for e in events if e["type"] in types and e["source"] != "fastag"), key=lambda e: e["ts"])
    for i, first in enumerate(candidates):
        cluster = [e for e in candidates[i:] if aware(e["ts"]) - aware(first["ts"]) <= AGREE_WINDOW]
        if len({e["source"] for e in cluster}) >= 2:
            times = [aware(e["ts"]) for e in cluster]
            return (max(times) if prefer_late else min(times)), cluster
    return None, []


def days_for(hours: float, terms: dict) -> int:
    rounding = terms.get("rounding", "ceil_day")
    if rounding == "pro_rata":
        return 0  # amount computed pro rata below
    return max(0, math.ceil(hours / 24))


def amount_for(hours: float, terms: dict) -> tuple[int, Paise]:
    if "scale" in terms:  # [{"from_day": 1, "to_day": 2, "per_day": 150000}, ...]
        days = days_for(hours, terms)
        total = 0
        for day in range(1, days + 1):
            for band in terms["scale"]:
                if band["from_day"] <= day <= band.get("to_day", 10**6):
                    total += int(band["per_day"])
                    break
        return days, total
    per_day = int(terms["per_day"])
    if terms.get("rounding") == "pro_rata":
        return 0, int(round(per_day * hours / 24))
    days = days_for(hours, terms)
    return days, days * per_day


def compute(events: list[dict], free_time_hours: float | None, terms: dict | None) -> DetentionResult:
    arrival, a_cluster = _bracket(events, ARRIVAL, prefer_late=True)
    release, r_cluster = _bracket(events, RELEASE, prefer_late=False)
    checks: list[Check] = []
    result = DetentionResult(claimable=False, arrival=arrival, release=release)
    if arrival is None or release is None:
        missing = "arrival" if arrival is None else "release"
        checks.append(Check("contract.detention", CheckOutcome.INFO,
                            f"{missing} is not bracketed by two independent timestamps; no detention claimed"))
        result.checks = checks
        return result
    srcs_a = sorted({e["source"] for e in a_cluster})
    srcs_r = sorted({e["source"] for e in r_cluster})
    checks.append(Check("contract.detention", CheckOutcome.PASS, f"arrival bracketed by {', '.join(srcs_a)}", value=arrival.isoformat()))
    checks.append(Check("contract.detention", CheckOutcome.PASS, f"release bracketed by {', '.join(srcs_r)}", value=release.isoformat()))
    fastag = [e for e in events if e["source"] == "fastag" and timedelta(0) <= arrival - aware(e["ts"]) <= FASTAG_WINDOW]
    if fastag:
        checks.append(Check("contract.detention", CheckOutcome.INFO, "FASTag ping corroborates the arrival window (not used to bracket)"))
    free = float(free_time_hours if free_time_hours is not None else 0)
    hours = max(0.0, (release - arrival).total_seconds() / 3600 - free)
    result.hours = round(hours, 2)
    result.evidence_ids = [e["evidence_id"] for e in a_cluster + r_cluster if e.get("evidence_id")]
    if hours <= 0:
        checks.append(Check("contract.detention", CheckOutcome.INFO, "within free time; no detention"))
        result.checks = checks
        return result
    if not terms:
        result.goodwill = True
        checks.append(Check("contract.detention", CheckOutcome.REVIEW,
                            f"{hours:.1f} h beyond free time, but no agreed detention terms: goodwill request only"))
        result.checks = checks
        return result
    result.days, result.amount = amount_for(hours, terms)
    result.claimable = result.amount > 0
    checks.append(Check("contract.detention", CheckOutcome.PASS,
                        f"{hours:.1f} h beyond {free:g} h free time", value={"hours": result.hours, "amount": result.amount}))
    result.checks = checks
    return result
