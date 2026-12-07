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
        return Response(get_store().get(m.storage_key), media_type=_mime(m))


def _mime(m: Media) -> str:
    """Browsers need the exact audio type to play a voice note."""
    if m.mime and m.mime != "application/octet-stream":
        return "audio/ogg" if m.mime.startswith("audio/ogg") else m.mime
    return m.mime or "application/octet-stream"


@router.get("/media/{sha}/mp3")
def media_mp3(sha: str) -> Response:
    """An MP3 copy of a voice note for browsers that can't play the original (e.g. OGG Opus on old Safari)."""
    from paytrail.settings import get_settings
    from paytrail.storage.audio import PLAYABLE, mp3_copy

    with session_scope() as s:
        m = s.get(Media, sha)
        if m is None or not (m.mime or "").startswith("audio"):
            raise HTTPException(404)
        data, mime = get_store().get(m.storage_key), _mime(m)
    if mime in PLAYABLE:
        return Response(data, media_type=mime)
    mp3 = mp3_copy(data, sha, get_settings().runs_dir / "audio_cache")
    if mp3 is None:
        raise HTTPException(404, "no ffmpeg to convert this voice note (pip install imageio-ffmpeg)")
    return Response(mp3, media_type="audio/mpeg")
