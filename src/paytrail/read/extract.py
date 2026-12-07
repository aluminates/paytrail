"""Fields from OCR text with GLiNER2. The model finds a span; Python keeps it only if it sits
on a line carrying one of the field's labels, and records the whole cell after the label."""

from __future__ import annotations

import re
from typing import Any

from paytrail.domain.models import Field
from paytrail.read.sie_client import SIEGateway, labelled_value


def windows(text: str, size: int, overlap: int) -> list[str]:
    tokens = re.findall(r"\S+\s*", text)
    if not tokens:
        return []
    step = max(1, size - overlap)
    parts = []
    for start in range(0, len(tokens), step):
        parts.append("".join(tokens[start : start + size]).strip())
        if start + size >= len(tokens):
            break
    return parts


def _squash(value: str) -> str:
    return re.sub(r"[\s|:]+", "", value).casefold()


def schema_for(spec: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": {n: {"type": "string", "description": f["description"]} for n, f in spec.items()}}


def extract_fields(gateway: SIEGateway, text: str, doc_type: str) -> tuple[dict[str, Field], list[str]]:
    spec = gateway.k.extraction["documents"].get(doc_type)
    if not spec:
        return {}, []
    limits = gateway.k.models["thresholds"]
    labels = {name: f["label"] for name, f in spec.items()}
    schema = schema_for(spec)
    model = gateway.k.model("extract")
    found: dict[str, Field] = {}
    notes: list[str] = []
    conflicts: set[str] = set()
    for window in windows(text, limits["extract_window_words"], limits["extract_window_overlap_words"]):
        data = gateway.extract(window, schema, labels)
        lines = window.splitlines()
        for name, value in data.items():
            if name not in spec or not isinstance(value, str) or not re.search(r"\w", value):
                continue
            value = value.strip().splitlines()[0].strip(" |")
            if _squash(value) not in _squash(window):
                notes.append(f"{doc_type}.{name}: '{value}' not in the text; dropped")
                continue
            cell = None
            for line in lines:
                if _squash(value) in _squash(line):
                    cell = labelled_value(line, spec[name]["label"])
                    if cell:
                        break
            if cell is None:
                notes.append(f"{doc_type}.{name}: '{value}' not on a labelled line; dropped")
                continue
            if name in found and _squash(found[name].value) != _squash(cell):
                conflicts.add(name)
            found.setdefault(name, Field(name=name, value=cell, confidence=0.9, model=model, source_line=cell))
    for name in conflicts:
        notes.append(f"{doc_type}.{name}: read twice with different values; left for review")
        found.pop(name, None)
    return found, notes
