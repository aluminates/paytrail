"""Escalation ladder and tone: polite nudge -> statement -> dispute packet -> s.16 interest
notice -> ODR (only on the owner's instruction). Suggests waiving small claims for big customers."""

from __future__ import annotations

from typing import Any

from paytrail.knowledge import Knowledge


def ladder(k: Knowledge) -> list[str]:
    return list(k.value("msmed.tone_policy", "ladder"))


def next_stage(current: str, reply: str | None, k: Knowledge) -> str:
    steps = ladder(k)
    if reply in ("accepted",):
        return "settled"
    if reply in ("promised_date", "asks_document", "partial"):
        return current  # answer at the same rung
    if current not in steps:  # a new case starts at the first rung
        return steps[0]
    i = steps.index(current)
    nxt = steps[min(i + 1, len(steps) - 1)]
    return "owner" if nxt == "odr_filing" else nxt


def tone(stage: str, profile: dict[str, Any]) -> str:
    if stage in ("polite_nudge", "statement_of_account"):
        return "warm"
    if profile.get("importance") == "high" and stage != "s16_interest_notice":
        return "firm but warm"
    return "firm"


def suggest_waive(amount_paise: int, profile: dict[str, Any], k: Knowledge) -> bool:
    small = int(k.defaults["waive_below_inr"]) * 100
    return amount_paise < small or (profile.get("importance") == "high" and amount_paise < 5 * small)


def stage_guidance(stage: str, k: Knowledge) -> str:
    return str(k.value("msmed.tone_policy", "defaults").get(stage, ""))
