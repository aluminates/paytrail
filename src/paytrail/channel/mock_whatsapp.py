"""Mock WhatsApp for the hackathon: inbound via POST /webhook/mock (or the simulator), outbound
appended to runs/whatsapp_outbox.jsonl and kept in memory for tests and the dashboard."""

from __future__ import annotations

import base64
import itertools
import json
from datetime import datetime
from typing import Any

from paytrail.channel.provider import Inbound
from paytrail.domain import clock
from paytrail.settings import get_settings

_counter = itertools.count(1)


class MockProvider:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.path = get_settings().runs_dir / "whatsapp_outbox.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _log(self, row: dict[str, Any]) -> str:
        row["id"] = f"wamid.mock.{next(_counter)}"
        row["ts"] = clock.now().isoformat()
        self.sent.append(row)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row["id"]

    def send_text(self, to: str, text: str, attachments: list[int] | None = None) -> str:
        return self._log({"to": to, "type": "text", "text": text, "attachments": attachments or []})

    def send_buttons(self, to: str, text: str, buttons: list[tuple[str, str]]) -> str:
        return self._log({"to": to, "type": "buttons", "text": text, "buttons": buttons})

    def parse_webhook(self, payload: dict[str, Any]) -> list[Inbound]:
        return parse_mock_payload(payload)


def parse_mock_payload(payload: dict[str, Any]) -> list[Inbound]:
        """{"id","from","type": text|image|audio|document|button,"text","media_b64","mime","filename","button","ts"}"""
        items = payload.get("messages") or [payload]
        out = []
        for m in items:
            ts = datetime.fromisoformat(m["ts"]) if m.get("ts") else clock.now()
            out.append(Inbound(
                provider_message_id=m["id"], sender=m["from"], kind=m.get("type", "text"), ts=clock.aware(ts),
                text=m.get("text"), media=base64.b64decode(m["media_b64"]) if m.get("media_b64") else None,
                mime=m.get("mime"), filename=m.get("filename"), button_payload=m.get("button"), context_id=m.get("context"),
            ))
        return out
