"""Render transport documents as phone-photo-like JPEGs, and return the text a perfect OCR would
read (the ground truth the mock SIE backend serves)."""

from __future__ import annotations

import io
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


def _font(size: int) -> ImageFont.ImageFont:
    for path in FONT_PATHS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def render(lines: list[str], *, stamp: str | None = None, signature: bool = False, quality: str = "ok",
           seed: int = 0, faint_stamp: bool = False) -> bytes:
    rng = random.Random(seed)
    width, line_h = 1000, 40
    height = 140 + line_h * len(lines) + (260 if (stamp or signature) else 60)
    image = Image.new("RGB", (width, height), (250, 249, 244))
    draw = ImageDraw.Draw(image)
    title, body = _font(34), _font(26)
    y = 50
    for i, line in enumerate(lines):
        draw.text((60, y), line, fill=(25, 25, 30), font=title if i == 0 else body)
        y += line_h + (14 if i == 0 else 0)
    if stamp:
        cx, cy = width - 260, y + 120
        layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.ellipse([cx - 150, cy - 95, cx + 150, cy + 95], outline=(60, 50, 160, 190), width=6)
        ld.text((cx - 105, cy - 40), "RECEIVED", fill=(60, 50, 160, 200), font=_font(30))
        ld.text((cx - 125, cy + 5), stamp[:20], fill=(60, 50, 160, 200), font=_font(20))
        layer = layer.rotate(rng.uniform(-12, 12), center=(cx, cy))
        if faint_stamp:  # dry ink pad, smudged: a real stamp a detector can miss
            layer = layer.filter(ImageFilter.GaussianBlur(3))
            layer.putalpha(layer.getchannel("A").point(lambda a: a // 4))
        image = Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")
        draw = ImageDraw.Draw(image)
    if signature:
        x0, y0 = 80, y + 150
        points = [(x0 + t * 6, y0 + 22 * math.sin(t / 2.3) + rng.uniform(-6, 6)) for t in range(45)]
        draw.line(points, fill=(20, 30, 110), width=4)
    image = image.rotate(rng.uniform(-2.5, 2.5), expand=True, fillcolor=(205, 200, 190))
    if quality == "unreadable":
        image = image.filter(ImageFilter.GaussianBlur(9)).point(lambda v: 150 + v // 4)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=45 if quality == "unreadable" else 62)
    return buffer.getvalue()


def lr_lines(op: dict, sh: dict, trip, lr_no: str, ewb: str, invoice_no: str, date_text: str) -> list[str]:
    return [f"{op['name'].upper()}, HUBBALLI", "LORRY RECEIPT", f"LR No: {lr_no}", f"LR Date: {date_text}",
            f"Consignor: {sh['name']}", f"Consignor GSTIN: {sh['gstin']}", f"Consignee: {sh['consignee']}",
            f"From: {trip.route.split('-')[0]}", f"To: {trip.route.split('-')[1]}", f"Vehicle No: {trip.vehicle_no}",
            f"Packages: {sh['packages']}", f"Actual Weight: {sh['kg']} kg", f"Invoice No: {invoice_no}",
            f"E-Way Bill No: {ewb}", "Freight: To be billed", "GST Payable By: Consignor"]


def pod_lines(op: dict, sh: dict, lr_no: str, received_date: str, received_time: str, receiver: str,
              packages: int, remark: str) -> list[str]:
    return [f"{op['name'].upper()}, HUBBALLI", "PROOF OF DELIVERY - CONSIGNEE COPY", f"LR No: {lr_no}",
            f"Consignee: {sh['consignee']}", f"Received On: {received_date}", f"Time: {received_time}",
            f"Received By: {receiver}", f"Packages Received: {packages}", f"Remark: {remark}"]


def ewb_lines(sh: dict, ewb: str, generated: str, valid: str, invoice_no: str, vehicle: str, lr_no: str, km: int) -> list[str]:
    return ["E-WAY BILL", f"E-Way Bill No: {ewb}", f"Generated Date: {generated}", f"Valid Upto: {valid}",
            f"GSTIN of Supplier: {sh['gstin']}", "GSTIN of Recipient: URP", f"Document No: {invoice_no}",
            f"Vehicle No: {vehicle}", f"Trans Doc No: {lr_no}", f"Approx Distance: {km} km"]


def invoice_lines(sh: dict, invoice_no: str, date_text: str, goods: str, packages: int, value: int) -> list[str]:
    """The shipper's tax invoice that travels with the goods (value in paise)."""
    def rs(p: int) -> str:
        return f"{p // 100:,}"
    return ["TAX INVOICE", sh["name"], f"Invoice No: {invoice_no}", f"Invoice Date: {date_text}",
            f"Seller GSTIN: {sh['gstin']}", f"Buyer: {sh['consignee']}", f"Goods: {goods}", f"Quantity: {packages}",
            f"Rate: {rs(value // packages)}", f"Total Value: {rs(value)}"]


def gate_pass_lines(sh: dict, vehicle: str, gate_in: str, gate_out: str) -> list[str]:
    return ["GATE PASS", sh["consignee"], f"Vehicle No: {vehicle}", f"Gate In: {gate_in}", f"Gate Out: {gate_out}"]


def weighbridge_lines(vehicle: str, gross: int, tare: int, when: str) -> list[str]:
    return ["WEIGHBRIDGE SLIP", f"Vehicle No: {vehicle}", f"Gross: {gross:,} kg", f"Tare: {tare:,} kg",
            f"Net: {gross - tare:,} kg", f"Date: {when}"]


def remittance_lines(sh: dict, pay_date: str, utr: str, lr_no: str, gross: int, lines: list[tuple[str, str, int, str | None]]) -> list[str]:
    def rs(p: int) -> str:
        return f"{p // 100:,}.{p % 100:02d}"

    out = ["PAYMENT ADVICE", f"Payer: {sh['name']}", f"Payment Date: {pay_date}", f"UTR: {utr}", f"LR No: {lr_no}",
           f"Gross: {rs(gross)}"]
    total = 0
    for ref, reason, amount, lr_ref in lines:
        middle = f"{reason} | LR {lr_ref}" if lr_ref else reason
        out.append(f"{ref} | {middle} | {rs(amount)}")
        total += amount
    out.append(f"Net Paid: {rs(gross - total)}")
    return out
