"""PDF uploads (remittance advice, Form 168). A PDF with a text layer is read directly: no SIE call.
A scanned PDF (images only) is rendered page by page to PNG and each page goes through SIE OCR, via
read/sie_client.py like any photo. The method is recorded on the document (pdf_text | pdf_ocr)."""

from __future__ import annotations

import io
import re

PDF_SCALE = 2.0  # ~144 dpi: readable for OCR, small enough to send


def text_layer(data: bytes) -> str | None:
    """The PDF's own text, or None when it has none worth using (a scan) or cannot be opened."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        pages = PdfReader(io.BytesIO(data)).pages
        text = "\n".join(page.extract_text() or "" for page in pages)
    except (PdfReadError, ValueError, KeyError, TypeError, OSError):
        return None
    return text if len(re.findall(r"\w", text)) >= 20 else None


def page_images(data: bytes, max_pages: int, scale: float = PDF_SCALE) -> list[bytes]:
    """PNG bytes for the first max_pages pages (deterministic for the same PDF and scale)."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        out = []
        for index in range(min(len(pdf), max_pages)):
            image = pdf[index].render(scale=scale).to_pil()
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=False)
            out.append(buffer.getvalue())
        return out
    finally:
        pdf.close()


def is_pdf(data: bytes, mime: str | None) -> bool:
    return (mime or "").lower() == "application/pdf" or data[:5] == b"%PDF-"
