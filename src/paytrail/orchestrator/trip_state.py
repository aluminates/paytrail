"""Trip state machine. Transitions are recorded as events; an illegal move goes to review."""

from __future__ import annotations

from sqlalchemy.orm import Session

from paytrail.db.models import Trip, TripEvent
from paytrail.domain import clock
from paytrail.domain.enums import TripState as S

ALLOWED: dict[str, set[str]] = {
    S.BOOKED: {S.LOADING, S.IN_TRANSIT, S.REACHED, S.DELIVERED, S.REVIEW},
    S.LOADING: {S.IN_TRANSIT, S.REACHED, S.DELIVERED, S.REVIEW},
    S.IN_TRANSIT: {S.REACHED, S.UNLOADING, S.DELIVERED, S.REVIEW},
    S.REACHED: {S.UNLOADING, S.DELIVERED, S.POD_RETAKE, S.POD_VERIFIED, S.REVIEW},
    S.UNLOADING: {S.DELIVERED, S.POD_RETAKE, S.POD_VERIFIED, S.REVIEW},
    S.DELIVERED: {S.POD_RETAKE, S.POD_VERIFIED, S.REVIEW},
    S.POD_RETAKE: {S.POD_RETAKE, S.POD_VERIFIED, S.REVIEW, S.DELIVERED},
    S.POD_VERIFIED: {S.BILLED, S.REVIEW},
    S.BILLED: {S.SUBMITTED, S.REVIEW},
    S.SUBMITTED: {S.PAID, S.SHORT_PAID, S.REVIEW},
    S.SHORT_PAID: {S.DISPUTED, S.CLOSED, S.PAID, S.REVIEW},
    S.DISPUTED: {S.CLOSED, S.PAID, S.REVIEW},
    S.PAID: {S.CLOSED, S.SHORT_PAID},
    S.REVIEW: set(S),  # a person can move it anywhere
    S.CLOSED: set(),
}

# Delivery-side events never move a trip backwards once it is billed.
EVENT_STATE = {"reached": S.REACHED, "gate_in": S.REACHED, "unloading_started": S.UNLOADING}


def transition(session: Session, trip: Trip, new_state: str, reason: str) -> bool:
    current = trip.state
    if new_state == current:
        return True
    if new_state not in ALLOWED.get(current, set()):
        session.add(TripEvent(trip_id=trip.id, type="state_refused", ts=clock.now(), source="system",
                              data={"from": current, "to": new_state, "reason": reason}))
        return False
    trip.state = new_state
    session.add(TripEvent(trip_id=trip.id, type="state_changed", ts=clock.now(), source="system",
                          data={"from": current, "to": new_state, "reason": reason}))
    return True
