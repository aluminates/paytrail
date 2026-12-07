"""An injectable clock so the time-lapse simulator and tests can move time.

All times are timezone-aware, in Asia/Kolkata for display; stored as UTC-aware datetimes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")

_frozen: datetime | None = None


def now() -> datetime:
    return _frozen if _frozen is not None else datetime.now(IST)


def set_now(value: datetime | None) -> None:
    """Freeze the clock (simulator/tests). None returns to real time."""
    global _frozen
    if value is not None and value.tzinfo is None:
        value = value.replace(tzinfo=IST)
    _frozen = value


def advance(delta: timedelta) -> datetime:
    global _frozen
    _frozen = (_frozen or datetime.now(IST)) + delta
    return _frozen


def aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as IST."""
    return value if value.tzinfo else value.replace(tzinfo=IST)
