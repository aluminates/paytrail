"""Plain data passed between layers (not database rows)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from paytrail.domain.enums import CheckOutcome, DocType, Verdict


@dataclass
class Field:
    name: str
    value: str
    confidence: float = 1.0
    model: str = ""
    source_line: str = ""


@dataclass
class ReadResult:
    """What the reading layer produced for one media file."""

    doc_type: DocType
    text: str = ""
    fields: dict[str, Field] = field(default_factory=dict)
    ocr_confidence: float = 1.0
    stamp_score: float | None = None
    signature_score: float | None = None
    language: str | None = None
    transcript_en: str | None = None
    intent: str | None = None
    problems: list[str] = field(default_factory=list)
    method: str = "photo_ocr"  # photo_ocr | pdf_text | pdf_ocr | text (a CSV / text upload)

    def get(self, name: str, default: str | None = None) -> str | None:
        f = self.fields.get(name)
        return f.value if f else default


@dataclass
class Check:
    rule_id: str
    outcome: CheckOutcome
    detail: str
    value: Any = None  # computed value (paise, hours, date) the drafts may cite

    @property
    def ok(self) -> bool:
        return self.outcome == CheckOutcome.PASS


@dataclass
class AllowedVerdict:
    verdict: Verdict
    amount: int = 0  # paise to contest (contest/partial) or recover (follow_up)
    note: str = ""


@dataclass
class TagEvaluation:
    """The verifier's answer for one deduction line: what it checked and what it allows."""

    tag: str
    checks: list[Check]
    allowed: list[AllowedVerdict]
    facts: dict[str, Any] = field(default_factory=dict)  # citable values for drafts
    legal_basis: list[str] = field(default_factory=list)

    @property
    def default(self) -> AllowedVerdict:
        return self.allowed[0]
