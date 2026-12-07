"""E-way bill validity (Rule 138(10)): 1 day per 200 km or part; a day runs to midnight of the
following day; expiry at 23:59 of the last day."""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta

from paytrail.domain.clock import IST, aware
from paytrail.knowledge import Knowledge


def valid_days(distance_km: int, k: Knowledge, odc: bool = False) -> int:
    validity = k.value("doc.eway_bill", "validity")
    per_day = validity["odc_km_per_day"] if odc else validity["normal_km_per_day"]
    return max(1, math.ceil(distance_km / per_day))


def expiry(generated_at: datetime, distance_km: int, k: Knowledge) -> datetime:
    days = valid_days(distance_km, k)
    last_day = aware(generated_at).astimezone(IST).date() + timedelta(days=days)
    return datetime.combine(last_day, time(23, 59), tzinfo=IST)


def delivered_within(generated_at: datetime, distance_km: int, delivered_at: datetime, k: Knowledge) -> bool:
    return aware(delivered_at) <= expiry(generated_at, distance_km, k)
