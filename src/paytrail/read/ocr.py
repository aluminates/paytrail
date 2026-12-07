"""Photo -> plain text lines. PaddleOCR-VL / LightOnOCR return Markdown with HTML tables; we
flatten it so each label sits on its value's line (cookbook pattern)."""

from __future__ import annotations

import html
import io
import re

from PIL import Image, ImageOps

from paytrail.read.sie_client import SIEGateway


def prepare_image(data: bytes, max_edge: int = 2048) -> bytes:
    """Upright (EXIF), RGB, at most max_edge px, PNG. WhatsApp JPEGs come in sideways often."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except Exception:
        return data
    image.thumbnail((max_edge, max_edge))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def plain_text(markdown: str) -> str:
    def table(match: re.Match[str]) -> str:
        rows = []
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", match.group(0), re.S):
            cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)
            parts = [re.sub(r"<[^>]+>", " ", re.sub(r"<br\s*/?>", " | ", c)) for c in cells]
            rows.append(" | ".join(re.sub(r"\s+", " ", p).strip() for p in parts))
        return "\n" + "\n".join(rows) + "\n"

    text = re.sub(r"<table[^>]*>.*?</table>", table, markdown, flags=re.S)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = re.sub(r"\*\*|^\s*(?:#+|[-*])\s+", "", text, flags=re.M)
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if re.fullmatch(r"[|:\-\s]*", s):
            continue
        if s.startswith("|"):
            s = " | ".join(c.strip() for c in s.strip("|").split("|"))
        lines.append(s)
    return html.unescape("\n".join(lines))


def read_image(gateway: SIEGateway, data: bytes) -> str:
    max_edge = int(gateway.k.models["thresholds"]["max_image_edge_px"])
    # Mock mode looks media up by the original bytes' hash; live mode gets the prepared PNG.
    image = prepare_image(data, max_edge) if gateway.live else data
    return plain_text(gateway.ocr(image))
