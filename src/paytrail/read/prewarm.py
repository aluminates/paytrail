"""Wake every SIE model the demo uses before the camera rolls (Serverless cold starts take minutes).
Each call carries a fresh input (a nonce), so the gateway's cache can't answer it: the model really runs."""

from __future__ import annotations

import io
import math
import struct
import time
import uuid
import wave
from typing import Any

from paytrail.read.sie_client import SIEGateway


def _image(text: str) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (480, 160), "white")
    ImageDraw.Draw(img).text((20, 60), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _audio(seed: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(800 * math.sin(i * (seed % 7 + 3) / 40))) for i in range(8000)))
    return buf.getvalue()


def prewarm(gw: SIEGateway) -> list[dict[str, Any]]:
    """[{role, model, seconds, ok, error}] for OCR, detect, speech, translate, extract, decide and guard."""
    nonce = uuid.uuid4().hex[:8]
    text = f"LR No: 45{nonce[:2]} reached the warehouse ({nonce})"
    image = _image(f"PROOF OF DELIVERY  LR No: 4511  ref {nonce}")
    calls = [
        ("ocr", lambda: gw.ocr(image)),
        ("detect", lambda: gw.detect(image)),
        ("speech", lambda: gw.transcribe(_audio(int(nonce, 16)), "wav", "hi")),
        ("translate", lambda: gw.translate(f"मैं गोदाम पहुँच गया हूँ {nonce}", "en")),
        ("extract", lambda: gw.extract(text, {"type": "object", "properties": {"lr_no": {"type": "string",
                                       "description": "LR number"}}}, {"lr_no": ["lr no"]})),
        ("decide", lambda: gw.decide(text, "What does the driver report?", {"reached": "arrived", "other": "anything else"},
                                     None)),
        ("guard", lambda: gw.guard(f"Please send the POD photo for LR 4511. {nonce}")),
    ]
    out = []
    for role, call in calls:
        started = time.perf_counter()
        try:
            call()
            ok, error = True, None
        except Exception as e:  # report, never raise: the demo continues on mock if needed
            ok, error = False, f"{type(e).__name__}: {str(e)[:160]}"
        out.append({"role": role, "model": gw.k.model(role), "seconds": round(time.perf_counter() - started, 1),
                    "ok": ok, "error": error})
    return out
