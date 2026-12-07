"""Documents the system writes (statements, sheets): stored in the media store and recorded as system
Evidence on the trip, so a draft attaches them by evidence id like any photo. Re-rendering the same
document for the same trip returns the existing evidence id (a refresh that changes nothing changes nothing)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db.models import Evidence, Media
from paytrail.domain import clock
from paytrail.storage.media import get_store, sha256


def store_document(session: Session, trip_id: int | None, html: str, title: str, role: str, **meta) -> int:
    data = html.encode("utf-8")
    sha = sha256(data)
    if session.get(Media, sha) is None:
        session.add(Media(sha256=sha, kind="text", mime="text/html", storage_key=get_store().put(data), sender="system"))
    for ev in session.scalars(select(Evidence).where(Evidence.trip_id == trip_id, Evidence.media_sha256 == sha)).all():
        if (ev.data or {}).get("role") == role:
            return ev.id
    ev = Evidence(trip_id=trip_id, source="system", media_sha256=sha, quoted_text=title, ts=clock.now(),
                  data={"role": role, **meta})
    session.add(ev)
    session.flush()
    return ev.id
