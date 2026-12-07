"""Run report: SIE calls, Claude tokens, seconds and (where prices are set) rupees, per trip and
in total. Cookbook convention: every run reports its SIE calls and run time, failures included."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db.models import AgentRun, SieCall
from paytrail.knowledge import get_knowledge
from paytrail.settings import get_settings


def report(session: Session) -> dict[str, Any]:
    k, s = get_knowledge(), get_settings()
    prices = k.models.get("prices_usd", {})
    calls = session.scalars(select(SieCall)).all()
    runs = session.scalars(select(AgentRun)).all()
    by_model: dict[str, dict[str, float]] = defaultdict(lambda: {"calls": 0, "cached": 0, "failed": 0, "ms": 0.0})
    per_trip: dict[int | None, int] = defaultdict(int)
    sie_usd = 0.0
    for c in calls:
        m = by_model[c.model]
        m["calls"] += 1
        m["cached"] += int(c.cached)
        m["failed"] += int(not c.ok)
        m["ms"] += c.ms
        per_trip[c.trip_id] += 1
        price = prices.get(c.model, {})
        if c.audio_seconds and price.get("per_audio_minute"):
            sie_usd += c.audio_seconds / 60 * price["per_audio_minute"]
    tokens_in = sum(r.input_tokens for r in runs)
    tokens_out = sum(r.output_tokens for r in runs)
    claude_usd = None
    if s.claude_input_usd_per_mtok is not None and s.claude_output_usd_per_mtok is not None:
        claude_usd = tokens_in / 1e6 * s.claude_input_usd_per_mtok + tokens_out / 1e6 * s.claude_output_usd_per_mtok
    by_loop: dict[str, dict[str, Any]] = defaultdict(lambda: {"runs": 0, "submitted": 0, "review": 0, "steps": 0, "seconds": 0.0})
    for r in runs:
        loop = by_loop[r.loop]
        loop["runs"] += 1
        loop["submitted"] += int(r.outcome == "submitted")
        loop["review"] += int(r.outcome != "submitted")
        loop["steps"] += r.steps
        loop["seconds"] += r.seconds
    trips = [t for t in per_trip if t is not None]
    return {
        "sie_mode": s.sie_mode, "llm_mode": s.llm_mode, "knowledge_version": k.version,
        "sie": {"total_calls": len(calls), "failed": sum(1 for c in calls if not c.ok),
                "seconds": round(sum(c.ms for c in calls) / 1000, 2), "by_model": dict(by_model),
                "calls_per_trip": round(sum(per_trip[t] for t in trips) / len(trips), 1) if trips else 0,
                "usd_priced_part": round(sie_usd, 4)},
        "claude": {"runs": len(runs), "input_tokens": tokens_in, "output_tokens": tokens_out,
                   "malformed_tool_calls": sum(r.malformed_tool_calls or 0 for r in runs),
                   "usd": round(claude_usd, 4) if claude_usd is not None else None, "by_loop": dict(by_loop)},
        "inr_known_costs": round((sie_usd + (claude_usd or 0)) * s.usd_inr, 2),
    }
