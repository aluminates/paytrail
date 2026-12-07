"""Inbound messages: verify (cloud), dedupe by provider message id, store media by sha256,
link to a trip, record the message, enqueue processing. Nothing here reads or decides."""

from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.channel.provider import Inbound
from paytrail.db import repositories as repo
from paytrail.db.models import InboundMessage, Media, Trip
from paytrail.db.session import session_scope
from paytrail.domain import clock
from paytrail.domain.enums import TripState
from paytrail.orchestrator.jobs import dispatch
from paytrail.storage.media import get_store, guess_kind, sha256

DELIVERY_STATES = {TripState.BOOKED, TripState.LOADING, TripState.IN_TRANSIT, TripState.REACHED, TripState.UNLOADING,
                   TripState.DELIVERED, TripState.POD_RETAKE}
LR_IN_TEXT = re.compile(r"\bLR\s*(?:no\.?)?\s*[-:#]?\s*([A-Z]{0,3}\d{3,})", re.I)


def trip_for_sender(session: Session, sender: str, text: str | None) -> int | None:
    if text and (m := LR_IN_TEXT.search(text)):
        trip = repo.trip_by_lr(session, m.group(1))
        if trip:
            return trip.id
    driver = repo.driver_by_phone(session, sender)
    if driver:
        now = clock.now()
        trips = session.scalars(select(Trip).where(Trip.driver_id == driver.id)
                                .order_by(Trip.dispatched_at.desc(), Trip.id.desc())).all()
        for trip in trips:
            started = trip.dispatched_at is None or clock.aware(trip.dispatched_at) <= now + timedelta(hours=1)
            if trip.state in DELIVERY_STATES and started:
                return trip.id
    return None


def ingest(items: list[Inbound]) -> list[str]:
    accepted = []
    for item in items:
        with session_scope() as session:
            if session.get(InboundMessage, item.provider_message_id):
                continue  # duplicate webhook delivery
            media_sha = None
            if item.media:
                kind, mime = guess_kind(item.mime or item.filename or "")
                media_sha = sha256(item.media)
                if session.get(Media, media_sha) is None:
                    key = get_store().put(item.media)
                    session.add(Media(sha256=media_sha, kind=kind, mime=mime or "application/octet-stream",
                                      storage_key=key, received_at=item.ts, sender=item.sender,
                                      provider_message_id=item.provider_message_id))
            session.add(InboundMessage(provider_message_id=item.provider_message_id, sender=item.sender, kind=item.kind,
                                       text=item.text, media_sha256=media_sha, received_at=item.ts,
                                       trip_id=trip_for_sender(session, item.sender, item.text),
                                       reply_to=item.button_payload, context_id=item.context_id))
        accepted.append(item.provider_message_id)
        dispatch("process_inbound", {"provider_message_id": item.provider_message_id},
                 key=f"inbound:{item.provider_message_id}")
    return accepted
