"""MADLAD translation: inbound Hindi/Kannada to English for processing, and an English gloss of
every outbound draft so the owner can read what he approves."""

from __future__ import annotations

from paytrail.read.sie_client import SIEGateway


def to_english(gateway: SIEGateway, text: str, source_language: str | None) -> str:
    if not text or source_language in (None, "en"):
        return text
    return gateway.translate(text, "en")


def gloss(gateway: SIEGateway, text: str, language: str) -> str | None:
    if language == "en":
        return None
    return gateway.translate(text, "en")
