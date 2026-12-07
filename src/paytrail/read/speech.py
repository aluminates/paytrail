"""Driver voice notes: Whisper (language from the driver's profile), then MADLAD to English,
then a Decide intent (reached / unloading started / released / problem) for detention."""

from __future__ import annotations

from paytrail.read.decide import voice_intent
from paytrail.read.sie_client import SIEGateway
from paytrail.read.translate import to_english


def read_voice(gateway: SIEGateway, audio: bytes, fmt: str, language: str | None) -> dict[str, str | None]:
    data = gateway.transcribe(audio, fmt, language)
    segments = data.get("segments")
    if isinstance(segments, list) and segments:
        text = " ".join(str(s.get("text", "")).strip() for s in segments if isinstance(s, dict)).strip()
    else:
        text = str(data.get("text") or "").strip()
    detected = data.get("language") or language
    english = to_english(gateway, text, detected)
    intent, _ = voice_intent(gateway, english or text)
    return {"text": text, "language": detected, "text_en": english, "intent": intent}
