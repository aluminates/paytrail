"""WhatsApp Cloud API (Meta Graph API) provider. Draft for production; the hackathon uses the
mock. Needs WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_APP_SECRET.

Business-initiated messages outside the 24-hour window need approved templates; the outbox
should switch to template sends for those (TODO before going live)."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime
from typing import Any

import httpx

from paytrail.channel.provider import Inbound
from paytrail.domain.clock import IST
from paytrail.settings import get_settings


def verify_signature(body: bytes, header: str | None) -> bool:
    secret = get_settings().whatsapp_app_secret
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


class CloudProvider:  # pragma: no cover - needs Meta credentials
    def __init__(self) -> None:
        s = get_settings()
        self.base = f"https://graph.facebook.com/{s.whatsapp_api_version}"
        self.phone_id = s.whatsapp_phone_number_id
        self.headers = {"Authorization": f"Bearer {s.whatsapp_token}"}

    def _post(self, body: dict[str, Any]) -> str:
        r = httpx.post(f"{self.base}/{self.phone_id}/messages", json=body, headers=self.headers, timeout=30)
        r.raise_for_status()
        return r.json()["messages"][0]["id"]

    def send_text(self, to: str, text: str, attachments: list[int] | None = None) -> str:
        return self._post({"messaging_product": "whatsapp", "to": to.lstrip("+"), "type": "text", "text": {"body": text[:4096]}})

    def send_buttons(self, to: str, text: str, buttons: list[tuple[str, str]]) -> str:
        return self._post({
            "messaging_product": "whatsapp", "to": to.lstrip("+"), "type": "interactive",
            "interactive": {"type": "button", "body": {"text": text[:1024]},
                            "action": {"buttons": [{"type": "reply", "reply": {"id": pid, "title": title[:20]}} for pid, title in buttons[:3]]}},
        })

    def _media(self, media_id: str) -> tuple[bytes, str]:
        meta = httpx.get(f"{self.base}/{media_id}", headers=self.headers, timeout=30).json()
        data = httpx.get(meta["url"], headers=self.headers, timeout=60).content
        return data, meta.get("mime_type", "")

    def parse_webhook(self, payload: dict[str, Any]) -> list[Inbound]:
        out: list[Inbound] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                for m in change.get("value", {}).get("messages", []):
                    ts = datetime.fromtimestamp(int(m["timestamp"]), tz=IST)
                    kind = m["type"]
                    item = Inbound(provider_message_id=m["id"], sender="+" + m["from"], kind=kind, ts=ts,
                                   context_id=(m.get("context") or {}).get("id"))
                    if kind == "text":
                        item.text = m["text"]["body"]
                    elif kind in ("image", "audio", "document"):
                        item.media, item.mime = self._media(m[kind]["id"])
                        item.text = m[kind].get("caption")
                        item.filename = m[kind].get("filename")
                    elif kind == "interactive":
                        item.kind = "button"
                        item.button_payload = m["interactive"].get("button_reply", {}).get("id")
                    out.append(item)
        return out
