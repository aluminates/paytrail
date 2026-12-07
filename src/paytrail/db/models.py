"""Database rows. The evidence store is append-only: corrections are new rows, never overwrites.
Money columns are integer paise. Every decision row carries knowledge_version.

Postgres in production (row-level security per operator: see db/rls.sql); SQLite works for
tests and a laptop demo.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from paytrail.domain import clock


def _now() -> datetime:
    return clock.now()


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class Operator(Base):
    __tablename__ = "operator"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    pan: Mapped[str] = mapped_column(String(10))
    gstin: Mapped[str | None] = mapped_column(String(15))
    gta_registered: Mapped[bool] = mapped_column(Boolean, default=False)
    issues_lr: Mapped[bool] = mapped_column(Boolean, default=True)
    forward_charge_option: Mapped[str | None] = mapped_column(String(8))  # None | FCM5 | FCM18 (Annexure V)
    annexure_v_filed_on: Mapped[date | None] = mapped_column(Date)
    annexure_v_fy: Mapped[str | None] = mapped_column(String(9))  # first financial year of the option, "2026-27"
    udyam_no: Mapped[str | None] = mapped_column(String(30))
    udyam_category: Mapped[str | None] = mapped_column(String(10))  # micro | small | medium
    udyam_date: Mapped[date | None] = mapped_column(Date)
    owner_phone: Mapped[str] = mapped_column(String(20))
    language: Mapped[str] = mapped_column(String(5), default="kn")


class Vehicle(Base):
    __tablename__ = "vehicle"
    id: Mapped[int] = mapped_column(primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("operator.id"))
    vehicle_no: Mapped[str] = mapped_column(String(15))
    owned_from: Mapped[date] = mapped_column(Date)
    owned_to: Mapped[date | None] = mapped_column(Date)
    gvw_kg: Mapped[int] = mapped_column(Integer, default=16000)


class Driver(Base):
    __tablename__ = "driver"
    id: Mapped[int] = mapped_column(primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("operator.id"))
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(20), index=True)
    language: Mapped[str] = mapped_column(String(5), default="kn")


class Shipper(Base):
    __tablename__ = "shipper"
    id: Mapped[int] = mapped_column(primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("operator.id"))
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    gstin: Mapped[str | None] = mapped_column(String(15))
    tan: Mapped[str | None] = mapped_column(String(10))  # TDS deductor account no.: how Form 168 names the payer
    entity_type: Mapped[str] = mapped_column(String(30))  # body_corporate | partnership_firm | registered_person | individual ...
    industry: Mapped[str] = mapped_column(String(30))  # fmcg | cement | fertiliser
    contact_name: Mapped[str] = mapped_column(String(100))
    contact_phone: Mapped[str] = mapped_column(String(20))
    contact_language: Mapped[str] = mapped_column(String(5), default="en")
    audit_liable: Mapped[bool] = mapped_column(Boolean, default=True)  # tds.deductor_scope
    on_treds: Mapped[bool] = mapped_column(Boolean, default=False)


class Contract(Base):
    __tablename__ = "contract"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipper_id: Mapped[int] = mapped_column(ForeignKey("shipper.id"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    credit_days: Mapped[int] = mapped_column(Integer, default=45)
    written_agreement: Mapped[bool] = mapped_column(Boolean, default=True)
    rate_basis: Mapped[str] = mapped_column(String(10), default="trip")  # trip | tonne
    rates: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # route -> paise (per trip or per tonne)
    free_time_hours: Mapped[float | None] = mapped_column(Float)
    detention: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # {"per_day": paise} | {"scale": [...]} | None
    weight_tolerance_pct: Mapped[float | None] = mapped_column(Float)
    hamali_borne_by: Mapped[str] = mapped_column(String(15), default="consignee")
    requires_stamped_pod: Mapped[bool] = mapped_column(Boolean, default=True)
    requires_original_pod: Mapped[bool] = mapped_column(Boolean, default=False)
    agreed_transit_days: Mapped[int | None] = mapped_column(Integer)
    penalty_clauses: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    terms_evidence_id: Mapped[int | None] = mapped_column(Integer)


class Trip(Base):
    __tablename__ = "trip"
    id: Mapped[int] = mapped_column(primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("operator.id"))
    code: Mapped[str] = mapped_column(String(20), unique=True)  # T01..T30
    lr_no: Mapped[str] = mapped_column(String(30), index=True)
    vehicle_no: Mapped[str] = mapped_column(String(15))
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("driver.id"))
    shipper_id: Mapped[int] = mapped_column(ForeignKey("shipper.id"))
    route: Mapped[str] = mapped_column(String(60))
    from_state: Mapped[str | None] = mapped_column(String(2))  # GST state code of the loading point (place of supply)
    distance_km: Mapped[int] = mapped_column(Integer)
    goods: Mapped[str] = mapped_column(String(60))
    packages: Mapped[int | None] = mapped_column(Integer)
    dispatched_kg: Mapped[int | None] = mapped_column(Integer)
    invoice_no: Mapped[str | None] = mapped_column(String(30))
    invoice_value: Mapped[int | None] = mapped_column(BigInteger)  # paise
    eway_bill_no: Mapped[str | None] = mapped_column(String(15))
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(20), default="booked")
    pod_retakes: Mapped[int] = mapped_column(Integer, default=0)
    accepted_on: Mapped[date | None] = mapped_column(Date)  # clean POD date = MSMED day zero
    events: Mapped[list[TripEvent]] = relationship(back_populates="trip", order_by="TripEvent.ts")


class TripEvent(Base):
    __tablename__ = "trip_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trip.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(30))  # voice_note | whatsapp_text | gate_pass | pod | fastag | weighbridge | system
    evidence_id: Mapped[int | None] = mapped_column(ForeignKey("evidence.id"))
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trip: Mapped[Trip] = relationship(back_populates="events")


class Media(Base):
    __tablename__ = "media"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # photo | voice | pdf | json | text
    mime: Mapped[str] = mapped_column(String(50))
    storage_key: Mapped[str] = mapped_column(String(200))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    sender: Mapped[str | None] = mapped_column(String(20))
    provider_message_id: Mapped[str | None] = mapped_column(String(80))


class InboundMessage(Base):
    """Dedupe table for channel webhooks: one row per provider message id."""

    __tablename__ = "inbound_message"
    provider_message_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    sender: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(10))
    text: Mapped[str | None] = mapped_column(Text)
    media_sha256: Mapped[str | None] = mapped_column(String(64))
    trip_id: Mapped[int | None] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    reply_to: Mapped[str | None] = mapped_column(String(80))  # button payloads (approve:<id>)
    context_id: Mapped[str | None] = mapped_column(String(80))  # WhatsApp: the message this one replies to


class Document(Base):
    __tablename__ = "document"
    id: Mapped[int] = mapped_column(primary_key=True)
    media_sha256: Mapped[str] = mapped_column(ForeignKey("media.sha256"))
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trip.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(25))
    ocr_model: Mapped[str] = mapped_column(String(80))
    read_method: Mapped[str] = mapped_column(String(10), default="photo_ocr")  # photo_ocr | pdf_text | pdf_ocr | text
    ocr_confidence: Mapped[float] = mapped_column(Float, default=1.0)
    text: Mapped[str] = mapped_column(Text, default="")
    stamp_score: Mapped[float | None] = mapped_column(Float)
    signature_score: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ExtractedField(Base):
    __tablename__ = "extracted_field"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    value: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    model: Mapped[str] = mapped_column(String(80))
    reviewed_by: Mapped[str | None] = mapped_column(String(40))  # human correction = new row
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trip.id"), index=True)
    source: Mapped[str] = mapped_column(String(30))  # photo | voice_note | message | field | event | system
    media_sha256: Mapped[str | None] = mapped_column(String(64))
    document_id: Mapped[int | None] = mapped_column(Integer)
    quoted_text: Mapped[str] = mapped_column(Text, default="")
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ComplianceDoc(Base):
    """Operator's s.393(4) declarations (per shipper, per tax year), Udyam, Form 168 extracts."""

    __tablename__ = "compliance_doc"
    id: Mapped[int] = mapped_column(primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("operator.id"))
    shipper_id: Mapped[int | None] = mapped_column(ForeignKey("shipper.id"))
    kind: Mapped[str] = mapped_column(String(30))
    tax_year: Mapped[str | None] = mapped_column(String(9))  # "2026-27"
    signed_date: Mapped[date | None] = mapped_column(Date)
    sent_date: Mapped[date | None] = mapped_column(Date)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence_id: Mapped[int | None] = mapped_column(Integer)


class CheckResult(Base):
    __tablename__ = "check_result"
    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(String(40), index=True)  # trip:12 | deduction:5 | message:9
    rule_id: Mapped[str] = mapped_column(String(60))
    outcome: Mapped[str] = mapped_column(String(10))
    detail: Mapped[str] = mapped_column(Text)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)
    knowledge_version: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Bill(Base):
    __tablename__ = "bill"
    id: Mapped[int] = mapped_column(primary_key=True)
    trip_id: Mapped[int] = mapped_column(ForeignKey("trip.id"), index=True)
    bill_no: Mapped[str] = mapped_column(String(30), unique=True)
    bill_date: Mapped[date] = mapped_column(Date)
    tax_mode: Mapped[str] = mapped_column(String(8))
    tax_note: Mapped[str] = mapped_column(Text, default="")
    subtotal: Mapped[int] = mapped_column(BigInteger)
    gst: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(15), default="draft")  # draft | held | submitted | paid | superseded
    version: Mapped[int] = mapped_column(Integer, default=1)  # >1: rebuilt before sending (late evidence)
    supersedes_id: Mapped[int | None] = mapped_column(Integer)  # the unsent bill this version replaces
    place_of_supply: Mapped[str | None] = mapped_column(String(2))  # GST state code of the recipient
    gstr1_reported: Mapped[bool] = mapped_column(Boolean, default=False)  # forward charge: invoice in our GSTR-1
    hold_reason: Mapped[str | None] = mapped_column(Text)
    submitted_on: Mapped[date | None] = mapped_column(Date)
    knowledge_version: Mapped[str] = mapped_column(String(20))
    lines: Mapped[list[BillLine]] = relationship(back_populates="bill", order_by="BillLine.id")


class BillLine(Base):
    __tablename__ = "bill_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    bill_id: Mapped[int] = mapped_column(ForeignKey("bill.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # freight | detention | gst
    tax_head: Mapped[str | None] = mapped_column(String(5))  # gst lines: cgst | sgst | igst
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[float] = mapped_column(Float, default=1)
    rate: Mapped[int] = mapped_column(BigInteger, default=0)
    amount: Mapped[int] = mapped_column(BigInteger)
    evidence_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    flags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    bill: Mapped[Bill] = relationship(back_populates="lines")


class Payment(Base):
    """Every payment from a shipper (history + new), for TDS aggregates and days-to-pay."""

    __tablename__ = "payment"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipper_id: Mapped[int] = mapped_column(ForeignKey("shipper.id"), index=True)
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("bill.id"))
    paid_on: Mapped[date] = mapped_column(Date)
    gross: Mapped[int] = mapped_column(BigInteger)
    tds: Mapped[int] = mapped_column(BigInteger, default=0)
    net: Mapped[int] = mapped_column(BigInteger)
    days_to_pay: Mapped[int | None] = mapped_column(Integer)
    historical: Mapped[bool] = mapped_column(Boolean, default=False)


class Remittance(Base):
    __tablename__ = "remittance"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipper_id: Mapped[int] = mapped_column(ForeignKey("shipper.id"))
    utr: Mapped[str] = mapped_column(String(30))
    payment_date: Mapped[date] = mapped_column(Date)
    gross: Mapped[int] = mapped_column(BigInteger)
    net: Mapped[int] = mapped_column(BigInteger)
    document_id: Mapped[int | None] = mapped_column(Integer)
    deductions: Mapped[list[Deduction]] = relationship(back_populates="remittance")


class Deduction(Base):
    __tablename__ = "deduction"
    id: Mapped[int] = mapped_column(primary_key=True)
    remittance_id: Mapped[int] = mapped_column(ForeignKey("remittance.id"), index=True)
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("bill.id"))
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trip.id"))
    line_ref: Mapped[str] = mapped_column(String(20))  # D1, D2 ... within the remittance
    reason_text: Mapped[str] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(BigInteger)
    referenced_lr: Mapped[str | None] = mapped_column(String(30))
    tag: Mapped[str | None] = mapped_column(String(40))
    tag_confidence: Mapped[float | None] = mapped_column(Float)
    allowed: Mapped[list[Any]] = mapped_column(JSON, default=list)
    verdict: Mapped[str | None] = mapped_column(String(12))
    contest_amount: Mapped[int] = mapped_column(BigInteger, default=0)
    rule_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    knowledge_version: Mapped[str | None] = mapped_column(String(20))
    remittance: Mapped[Remittance] = relationship(back_populates="deductions")


class Case(Base):
    """A dispute or collection case: the escalation ladder per shipper and trip."""

    __tablename__ = "case_"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipper_id: Mapped[int] = mapped_column(ForeignKey("shipper.id"))
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trip.id"))
    deduction_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    amount: Mapped[int] = mapped_column(BigInteger, default=0)
    stage: Mapped[str] = mapped_column(String(30), default="polite_nudge")
    status: Mapped[str] = mapped_column(String(15), default="open")  # open | settled | waived | owner
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history: Mapped[list[Any]] = mapped_column(JSON, default=list)


class Message(Base):
    """The outbox (outbound drafts) and the log of inbound texts. Only approved rows are sent."""

    __tablename__ = "message"
    id: Mapped[int] = mapped_column(primary_key=True)
    direction: Mapped[str] = mapped_column(String(4))  # out | in
    channel: Mapped[str] = mapped_column(String(10), default="whatsapp")
    to: Mapped[str] = mapped_column(String(20))
    audience: Mapped[str] = mapped_column(String(10))  # driver | shipper | owner
    language: Mapped[str] = mapped_column(String(5), default="en")
    template: Mapped[str] = mapped_column(Text)  # with {{fact:...}} / {{rule:...}} placeholders
    text: Mapped[str] = mapped_column(Text, default="")  # rendered (PII still masked)
    gloss_en: Mapped[str | None] = mapped_column(Text)
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attachments: Mapped[list[Any]] = mapped_column(JSON, default=list)
    superseded_attachments: Mapped[list[Any]] = mapped_column(JSON, default=list)  # replaced before sending
    history: Mapped[list[Any]] = mapped_column(JSON, default=list)  # {"at", "note"}: changes while waiting
    state: Mapped[str] = mapped_column(String(20), default="drafted")
    problems: Mapped[list[Any]] = mapped_column(JSON, default=list)
    loop: Mapped[str] = mapped_column(String(15))
    trip_id: Mapped[int | None] = mapped_column(Integer, index=True)
    case_id: Mapped[int | None] = mapped_column(Integer)
    agent_run_id: Mapped[int | None] = mapped_column(Integer)
    max_amount: Mapped[int] = mapped_column(BigInteger, default=0)
    evidence_opened: Mapped[bool] = mapped_column(Boolean, default=False)
    guard_warning: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # {verdict, categories, note}: owner must read
    guard_warning_ack: Mapped[str | None] = mapped_column(String(40))  # who acknowledged it, before approving
    approved_by: Mapped[str | None] = mapped_column(String(40))
    provider_message_id: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentRun(Base):
    __tablename__ = "agent_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    loop: Mapped[str] = mapped_column(String(15))
    subject: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(40))
    prompt_version: Mapped[str] = mapped_column(String(20))
    knowledge_version: Mapped[str] = mapped_column(String(20))
    steps: Mapped[int] = mapped_column(Integer, default=0)
    revisions: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    seconds: Mapped[float] = mapped_column(Float, default=0)
    outcome: Mapped[str] = mapped_column(String(15))  # submitted | review | error
    malformed_tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    stopped: Mapped[str | None] = mapped_column(Text)
    log: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SieCall(Base):
    __tablename__ = "sie_call"
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(80))
    input_hash: Mapped[str] = mapped_column(String(64))
    ms: Mapped[float] = mapped_column(Float)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text)
    trip_id: Mapped[int | None] = mapped_column(Integer, index=True)
    audio_seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Job(Base):
    __tablename__ = "job"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(120), unique=True)  # idempotency: (kind, input hash)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ReviewItem(Base):
    """The human review queue: low-confidence reads, judgement rules, failed agent runs."""

    __tablename__ = "review_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(String(40), index=True)
    reason: Mapped[str] = mapped_column(String(40))  # low_confidence | lr_mismatch | agent_failed | judgement | high_value
    detail: Mapped[str] = mapped_column(Text)
    trip_id: Mapped[int | None] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
