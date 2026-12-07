"""Channel provider interface. The mock and the WhatsApp Cloud API share it, so moving from the
hackathon demo to the real API is a config change (WHATSAPP_PROVIDER=cloud)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from paytrail.settings import get_settings


@dataclass
class Inbound:
    provider_message_id: str
    sender: str
    kind: str  # text | image | audio | document | button
    ts: datetime
    text: str | None = None
    media: bytes | None = None
    mime: str | None = None
    filename: str | None = None
    button_payload: str | None = None
    context_id: str | None = None


class ChannelProvider(Protocol):
    def send_text(self, to: str, text: str, attachments: list[int] | None = None) -> str: ...
    def send_buttons(self, to: str, text: str, buttons: list[tuple[str, str]]) -> str: ...
    def parse_webhook(self, payload: dict[str, Any]) -> list[Inbound]: ...


@lru_cache
def get_provider() -> ChannelProvider:
    if get_settings().whatsapp_provider == "cloud":
        from paytrail.channel.whatsapp_cloud import CloudProvider

        return CloudProvider()
    from paytrail.channel.mock_whatsapp import MockProvider

    return MockProvider()
