from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from paytrail.db.models import Evidence, Media
from paytrail.db.session import session_scope
from paytrail.storage.media import get_store

router = APIRouter(tags=["evidence"])


@router.get("/evidence/{evidence_id}")
def evidence(evidence_id: int) -> dict:
    with session_scope() as s:
        e = s.get(Evidence, evidence_id)
        if e is None:
            raise HTTPException(404)
        return {"id": e.id, "trip_id": e.trip_id, "source": e.source, "ts": e.ts, "quoted_text": e.quoted_text,
                "data": e.data, "media_url": f"/api/media/{e.media_sha256}" if e.media_sha256 else None}


@router.get("/media/{sha}")
def media(sha: str) -> Response:
    with session_scope() as s:
        m = s.get(Media, sha)
        if m is None:
            raise HTTPException(404)
        return Response(get_store().get(m.storage_key), media_type=m.mime)
