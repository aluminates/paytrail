"""Read one media file end to end: OCR -> doc type -> fields (-> stamp/signature for a POD),
or speech -> English -> intent for a voice note. Returns fields with confidence; never decides."""

from __future__ import annotations

from paytrail.domain.enums import DocType
from paytrail.domain.models import Field, ReadResult
from paytrail.read import pdf
from paytrail.read.decide import classify
from paytrail.read.extract import extract_fields
from paytrail.read.ocr import read_image
from paytrail.read.sie_client import SIECallFailed, SIEGateway
from paytrail.read.speech import read_voice
from paytrail.read.stamp import stamp_and_signature
from paytrail.settings import get_settings

KEY_FIELDS = {
    "lr": ["lr_no", "consignee", "vehicle_no"],
    "pod": ["lr_no", "received_date"],
    "eway_bill": ["eway_bill_no", "valid_upto"],
    "invoice": ["invoice_no", "total_value"],
    "remittance": ["utr", "net_paid"],
    "gate_pass": ["gate_in"],
    "weighbridge": ["net_kg"],
}


def detect_doc_type(gateway: SIEGateway, text: str) -> DocType:
    lowered = text.lower()
    keywords = gateway.k.extraction["doc_type_keywords"]
    for name in gateway.k.extraction["doc_type_order"]:
        if any(word in lowered for word in keywords[name]):
            return DocType(name)
    if len(text) < 20:
        return DocType.UNKNOWN
    criteria = {name: f"a {name.replace('_', ' ')} document" for name in keywords}
    label, _, _ = classify(gateway, text[:1500], "Which transport document is this?", criteria, keywords)
    return DocType(label) if label else DocType.UNKNOWN


TEXT_MIMES = ("text/", "application/csv", "application/json")


def read_text(gateway: SIEGateway, data: bytes, mime: str | None) -> tuple[str, str, list[str]]:
    """(text, method, problems). A text/CSV upload as is; a PDF by its text layer, else page OCR; a photo by OCR."""
    if (mime or "").lower().startswith(TEXT_MIMES):
        return data.decode("utf-8", errors="replace"), "text", []
    if pdf.is_pdf(data, mime):
        layer = pdf.text_layer(data)
        if layer is not None:
            return layer, "pdf_text", []
        try:
            pages = pdf.page_images(data, get_settings().pdf_max_pages)
        except Exception as error:  # not a PDF pdfium can open: a garbled upload goes to review
            return "", "pdf_ocr", [f"PDF could not be opened: {type(error).__name__}"]
        return "\n".join(read_image(gateway, page) for page in pages), "pdf_ocr", []
    return read_image(gateway, data), "photo_ocr", []


def read_photo(gateway: SIEGateway, data: bytes, hint: DocType | None = None, mime: str | None = None) -> ReadResult:
    """Any document upload: photo, scanned or text PDF, CSV/text export."""
    try:
        text, method, problems = read_text(gateway, data, mime)
    except SIECallFailed as error:
        return ReadResult(doc_type=hint or DocType.UNKNOWN, ocr_confidence=0.0, problems=[str(error)])
    min_chars = int(gateway.k.models["thresholds"]["min_ocr_chars"])
    doc_type = detect_doc_type(gateway, text) if len(text) >= min_chars else (hint or DocType.UNKNOWN)
    result = ReadResult(doc_type=doc_type, text=text, method=method, problems=problems)
    if len(text) < min_chars:
        result.ocr_confidence = 0.2
        result.problems.append(f"OCR read only {len(text)} characters (minimum {min_chars})")
        return result
    try:
        fields, notes = extract_fields(gateway, text, doc_type.value)
    except SIECallFailed as error:
        fields, notes = {}, [str(error)]
    result.fields = fields
    result.problems.extend(notes)
    keys = KEY_FIELDS.get(doc_type.value, [])
    found = sum(1 for k in keys if k in fields)
    result.ocr_confidence = round(0.6 + 0.4 * (found / len(keys)), 2) if keys else 0.9
    if doc_type == DocType.POD and method == "photo_ocr":
        try:
            result.stamp_score, result.signature_score = stamp_and_signature(gateway, data)
        except SIECallFailed as error:
            result.problems.append(f"stamp check failed: {error}")
        remark = result.get("remark")
        if remark and not remark.isascii():  # Kannada/Hindi remark: classify the MADLAD English, keep the original
            try:
                result.fields["remark_en"] = Field("remark_en", gateway.translate(remark, "en"),
                                                   model=gateway.k.model("translate"))
            except SIECallFailed as error:
                result.problems.append(f"remark translation failed: {error}")
    return result


def read_audio(gateway: SIEGateway, data: bytes, fmt: str, language: str | None) -> ReadResult:
    try:
        voice = read_voice(gateway, data, fmt, language)
    except SIECallFailed as error:
        return ReadResult(doc_type=DocType.UNKNOWN, ocr_confidence=0.0, problems=[str(error)])
    return ReadResult(
        doc_type=DocType.UNKNOWN,
        text=voice["text"] or "",
        language=voice["language"],
        transcript_en=voice["text_en"],
        intent=voice["intent"],
        ocr_confidence=0.9 if voice["text"] else 0.0,
    )
