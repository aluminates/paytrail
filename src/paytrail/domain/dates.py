"""Lenient date parsing for values read off Indian documents (05-12-2026, 5 Dec 2026, 2026-12-05 14:30)."""

from __future__ import annotations

import re
from datetime import date, datetime

from paytrail.domain.clock import IST

DATE_FORMATS = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d/%m/%y"]
TIME_FORMATS = ["%H:%M", "%I:%M %p", "%I:%M%p", "%H.%M"]


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    text = value.strip()
    text = re.split(r"\s+\d{1,2}[:.]\d{2}", text)[0].strip() if re.search(r"\d{1,2}[:.]\d{2}", text) else text
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_datetime(value: str | None, default_day: date | None = None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    m = re.search(r"(\d{1,2}[:.]\d{2}\s*(?:[AaPp][Mm])?)", text)
    day = parse_date(text) or default_day
    if day is None:
        return None
    if not m:
        return datetime.combine(day, datetime.min.time(), tzinfo=IST)
    clock_text = m.group(1).replace(" ", "").upper()
    for fmt in TIME_FORMATS:
        try:
            t = datetime.strptime(clock_text, fmt.replace(" ", "")).time()
            return datetime.combine(day, t, tzinfo=IST)
        except ValueError:
            continue
    return datetime.combine(day, datetime.min.time(), tzinfo=IST)


def parse_int(value: str | None) -> int | None:
    if not value:
        return None
    m = re.search(r"-?\d[\d,]*", value)
    return int(m.group(0).replace(",", "")) if m else None
