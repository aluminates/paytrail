"""The fixed workflows. Each job handler opens its own session; agents are called only where a
person must reply (POD retake, deduction reply, follow-up, unusual bill packet)."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from paytrail.agents.deduction import run_deduction
from paytrail.agents.followup import run_followup
from paytrail.agents.packet import run_packet
from paytrail.agents.pod_gate import run_pod_gate
from paytrail.billing.bill import build_bill as assemble_bill
from paytrail.billing.bill import contract_for
from paytrail.db import repositories as repo
from paytrail.db.models import (
    Bill,
    Case,
    Deduction,
    Document,
    Evidence,
    ExtractedField,
    InboundMessage,
    Media,
    Message,
    Operator,
    Payment,
    Remittance,
    Shipper,
    Trip,
    TripEvent,
)
from paytrail.db.session import session_scope
from paytrail.deductions import context as dctx
from paytrail.deductions import form168
from paytrail.deductions.classify import tag_line
from paytrail.deductions.remittance import parse as parse_remittance
from paytrail.deductions.verdicts import allowed_dicts, needs_owner
from paytrail.domain import clock
from paytrail.domain.dates import parse_date, parse_datetime
from paytrail.domain.enums import DocType, MessageState, TripState
from paytrail.domain.models import ReadResult
from paytrail.knowledge import get_knowledge
from paytrail.observability.tracing import span
from paytrail.orchestrator import bill_refresh
from paytrail.orchestrator.jobs import dispatch
from paytrail.orchestrator.trip_state import EVENT_STATE, transition
from paytrail.outbox.approval import handle_button
from paytrail.read import guard as guard_mod
from paytrail.read.decide import reply_class, voice_intent
from paytrail.read.pipeline import read_audio, read_photo
from paytrail.read.sie_client import current_trip_id, get_gateway
from paytrail.read.translate import to_english
from paytrail.relationship import cases
from paytrail.settings import get_settings
from paytrail.storage.media import get_store
from paytrail.verify import engine, msmed
from paytrail.verify.detention import compute as compute_detention
from paytrail.verify.documents import cross_match
from paytrail.verify.pod import check_pod, pod_outcome

log = logging.getLogger(__name__)

ROLE = {DocType.LR: "lr_image", DocType.POD: "pod_image", DocType.EWAY_BILL: "ewb_image", DocType.INVOICE: "invoice_image",
        DocType.GATE_PASS: "gate_pass_image", DocType.WEIGHBRIDGE: "weighbridge_image",
        DocType.REMITTANCE: "remittance_image", DocType.DECLARATION: "declaration_image", DocType.FORM_168: "form_168"}


def _save_document(session, msg: InboundMessage, result: ReadResult, model: str) -> Document:
    doc = Document(media_sha256=msg.media_sha256, trip_id=msg.trip_id, doc_type=result.doc_type.value,
                   ocr_model=model if result.method in ("photo_ocr", "pdf_ocr") else result.method, read_method=result.method,
                   ocr_confidence=result.ocr_confidence, text=result.text, stamp_score=result.stamp_score,
                   signature_score=result.signature_score)
    session.add(doc)
    session.flush()
    for f in result.fields.values():
        session.add(ExtractedField(document_id=doc.id, name=f.name, value=f.value, confidence=f.confidence, model=f.model))
    return doc


def _event(session, trip_id: int, kind: str, ts, source: str, evidence_id: int | None, **data) -> None:
    session.add(TripEvent(trip_id=trip_id, type=kind, ts=ts, source=source, evidence_id=evidence_id, data=data))


def _late_evidence(session, trip_id: int | None, evidence_id: int) -> None:
    """New evidence on a trip whose bill is drafted but not sent: refresh the draft (Task D)."""
    bill = repo.bill_for_trip(session, trip_id) if trip_id else None
    if bill is not None and bill.status == "draft":
        dispatch("refresh_bill", {"trip_id": trip_id, "evidence_id": evidence_id}, key=f"refresh_bill:{evidence_id}")


def refresh_bill(trip_id: int, evidence_id: int) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session, span("refresh_bill", trip_id=trip_id):
        outcome = bill_refresh.refresh(session, session.get(Trip, trip_id), session.get(Evidence, evidence_id), k, gw)
        log.info("refresh_bill trip %s evidence %s: %s", trip_id, evidence_id, outcome)


# ---------------------------------------------------------------------------------------------
# intake
# ---------------------------------------------------------------------------------------------


def process_inbound(provider_message_id: str) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session:
        msg = session.get(InboundMessage, provider_message_id)
        token = current_trip_id.set(msg.trip_id)
        try:
            _process(session, msg, k, gw)
        finally:
            current_trip_id.reset(token)


def _sender_role(session, sender: str) -> str:
    if sender == get_settings().owner_phone:
        return "owner"
    if repo.driver_by_phone(session, sender):
        return "driver"
    if repo.shipper_by_phone(session, sender):
        return "shipper"
    return "clerk" if sender == "clerk" else "unknown"


def _process(session, msg: InboundMessage, k, gw) -> None:
    role = _sender_role(session, msg.sender)
    if msg.reply_to:
        if role == "owner":
            handle_button(session, msg.reply_to, "owner", k, gw)
        return
    if msg.media_sha256:
        media = session.get(Media, msg.media_sha256)
        data = get_store().get(media.storage_key)
        if media.kind == "voice":
            _voice(session, msg, data, media, k, gw)
        else:
            _document(session, msg, data, k, gw, role, media.mime)
        return
    if not msg.text:
        return
    if role == "shipper":
        dispatch("shipper_reply", {"provider_message_id": msg.provider_message_id}, key=f"reply:{msg.provider_message_id}")
    elif role == "driver" and msg.trip_id:
        english = to_english(gw, msg.text, None if msg.text.isascii() else "auto")
        intent, _ = voice_intent(gw, english)
        ev = Evidence(trip_id=msg.trip_id, source="message", quoted_text=msg.text, ts=msg.received_at,
                      data={"role": f"text_{intent or 'other'}", "english": english})
        session.add(ev)
        session.flush()
        if intent in ("reached", "unloading_started", "released"):
            _event(session, msg.trip_id, intent, msg.received_at, "whatsapp_text", ev.id)
            if intent in EVENT_STATE:
                transition(session, session.get(Trip, msg.trip_id), EVENT_STATE[intent], f"driver text: {intent}")
        _late_evidence(session, msg.trip_id, ev.id)
    else:
        repo.open_review(session, f"inbound:{msg.provider_message_id}", "unknown_sender", msg.text[:300], msg.trip_id)


def _voice(session, msg: InboundMessage, data: bytes, media: Media, k, gw) -> None:
    driver = repo.driver_by_phone(session, msg.sender)
    fmt = (media.mime.split("/")[-1] if media.mime else "ogg").replace("mpeg", "mp3")
    result = read_audio(gw, data, fmt, driver.language if driver else None)
    ev = Evidence(trip_id=msg.trip_id, source="voice_note", media_sha256=msg.media_sha256, ts=msg.received_at,
                  quoted_text=result.transcript_en or result.text,
                  data={"role": f"voice_{result.intent or 'other'}", "transcript": result.text, "language": result.language,
                        "english": result.transcript_en, "intent": result.intent})
    session.add(ev)
    session.flush()
    if not msg.trip_id:
        repo.open_review(session, f"inbound:{msg.provider_message_id}", "no_trip", "voice note not linked to a trip", None)
        return
    if result.intent in ("reached", "unloading_started", "released"):
        _event(session, msg.trip_id, result.intent, msg.received_at, "voice_note", ev.id, transcript=result.text)
        if result.intent in EVENT_STATE:
            transition(session, session.get(Trip, msg.trip_id), EVENT_STATE[result.intent], f"voice note: {result.intent}")
    elif result.intent == "problem":
        repo.open_review(session, f"trip:{msg.trip_id}", "driver_problem", result.transcript_en or result.text, msg.trip_id)
    _late_evidence(session, msg.trip_id, ev.id)


def _document(session, msg: InboundMessage, data: bytes, k, gw, role: str, mime: str | None = None) -> None:
    result = read_photo(gw, data, mime=mime)
    doc = _save_document(session, msg, result, k.model("ocr"))
    ev = Evidence(trip_id=msg.trip_id, source="photo", media_sha256=msg.media_sha256, document_id=doc.id,
                  ts=msg.received_at, quoted_text=result.text[:500], data={"role": ROLE.get(result.doc_type, "photo")})
    session.add(ev)
    session.flush()
    min_conf = float(k.agents["review"]["min_ocr_confidence"])
    if result.doc_type == DocType.REMITTANCE:
        dispatch("process_remittance", {"document_id": doc.id, "sender": msg.sender}, key=f"remittance:{doc.id}")
        return
    if result.doc_type == DocType.FORM_168:
        dispatch("process_form168", {"document_id": doc.id}, key=f"form168:{doc.id}")
        return
    if result.doc_type == DocType.UNKNOWN or (result.ocr_confidence < min_conf and result.doc_type != DocType.POD):
        repo.open_review(session, f"document:{doc.id}", "low_confidence",
                         f"photo could not be read reliably ({result.ocr_confidence:.2f}): {'; '.join(result.problems)[:300]}",
                         msg.trip_id)
        if msg.trip_id and result.doc_type in (DocType.UNKNOWN, DocType.POD) \
                and repo.bill_for_trip(session, msg.trip_id) is None:  # a billed trip isn't reopened by a stray photo
            transition(session, session.get(Trip, msg.trip_id), TripState.REVIEW, "unreadable photo")
        return
    if not msg.trip_id:
        repo.open_review(session, f"document:{doc.id}", "no_trip", f"{result.doc_type} not linked to a trip", None)
        return
    trip = session.get(Trip, msg.trip_id)
    if result.doc_type == DocType.POD:
        received = parse_datetime(f"{result.get('received_date', '')} {result.get('received_time', '')}".strip())
        if received:
            _event(session, trip.id, "pod_signed", received, "pod", ev.id)
        if repo.bill_for_trip(session, trip.id) is None:
            transition(session, trip, TripState.DELIVERED, "POD received")
        session.flush()
        dispatch("verify_pod", {"trip_id": trip.id, "document_id": doc.id}, key=f"verify_pod:{doc.id}")
    elif result.doc_type == DocType.GATE_PASS:
        for field, kind in (("gate_in", "gate_in"), ("gate_out", "gate_out")):
            ts = parse_datetime(result.get(field))
            if ts:
                _event(session, trip.id, kind, ts, "gate_pass", ev.id)
        _late_evidence(session, trip.id, ev.id)
    elif result.doc_type == DocType.WEIGHBRIDGE:
        _late_evidence(session, trip.id, ev.id)
    elif result.doc_type in (DocType.LR, DocType.EWAY_BILL, DocType.INVOICE):
        if result.doc_type == DocType.LR:
            transition(session, trip, TripState.IN_TRANSIT, "LR photo received at dispatch")
        lr = repo.latest_doc(session, trip.id, "lr")[1]
        ewb = repo.latest_doc(session, trip.id, "eway_bill")[1]
        inv = repo.latest_doc(session, trip.id, "invoice")[1]
        checks = cross_match({"lr_no": trip.lr_no, "invoice_no": trip.invoice_no, "eway_bill_no": trip.eway_bill_no,
                              "vehicle_no": trip.vehicle_no}, lr, ewb, inv, k)
        repo.save_checks(session, f"trip:{trip.id}", checks, k.version)
        if any(c.outcome == "review" for c in checks):
            repo.open_review(session, f"trip:{trip.id}", "document_mismatch",
                             "; ".join(c.detail for c in checks if c.outcome == "review"), trip.id)


# ---------------------------------------------------------------------------------------------
# loop 1: POD gate
# ---------------------------------------------------------------------------------------------


def verify_pod(trip_id: int, document_id: int) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session, span("verify_pod", trip_id=trip_id):
        trip = session.get(Trip, trip_id)
        doc = session.get(Document, document_id)
        fields = repo.doc_fields(session, doc.id)
        read = ReadResult(doc_type=DocType.POD, text=doc.text, ocr_confidence=doc.ocr_confidence,
                          stamp_score=doc.stamp_score, signature_score=doc.signature_score)
        from paytrail.domain.models import Field

        read.fields = {n: Field(n, v) for n, v in fields.items()}
        contract = contract_for(session, trip)
        checks = check_pod(read, trip.lr_no, k, float(k.agents["review"]["min_ocr_confidence"]),
                           contract.requires_stamped_pod if contract else True)
        repo.save_checks(session, f"trip:{trip.id}", checks, k.version)
        outcome = pod_outcome(checks)
        if outcome == "pass" and repo.bill_for_trip(session, trip.id) is not None:
            # a POD retake after the bill was built: refresh the unsent draft, never a second bill
            ev = session.scalars(select(Evidence).where(Evidence.document_id == doc.id)).first()
            if ev is not None:
                _late_evidence(session, trip.id, ev.id)
        elif outcome == "pass":
            trip.accepted_on = parse_date(fields.get("received_date")) or clock.now().date()
            transition(session, trip, TripState.POD_VERIFIED, "POD passed all checks")
            session.flush()
            dispatch("build_bill", {"trip_id": trip.id}, key=f"build_bill:{trip.id}")
        elif outcome == "retake":
            trip.pod_retakes += 1
            transition(session, trip, TripState.POD_RETAKE, "POD failed a check")
            failures = [c.detail for c in checks if c.outcome == "fail"]
            if trip.pod_retakes <= int(k.agents["loops"]["pod_gate"]["max_retakes"]):
                run_pod_gate(session, trip, k, gw, failures)
            else:
                repo.open_review(session, f"trip:{trip.id}", "pod_escalation",
                                 "POD still failing after the allowed retakes: owner calls the consignee", trip.id)
        else:
            transition(session, trip, TripState.REVIEW, "POD needs a person")
            for c in checks:
                if c.outcome == "review":
                    reason = "lr_mismatch" if "does not match" in c.detail else "low_confidence"
                    repo.open_review(session, f"trip:{trip.id}", reason, c.detail, trip.id)


# ---------------------------------------------------------------------------------------------
# loop 2: bill
# ---------------------------------------------------------------------------------------------


def build_bill(trip_id: int) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session, span("build_bill", trip_id=trip_id):
        trip = session.get(Trip, trip_id)
        contract = contract_for(session, trip)
        detention = compute_detention(repo.events_for(session, trip.id), contract.free_time_hours if contract else None,
                                      contract.detention if contract else None)
        repo.save_checks(session, f"trip:{trip.id}", detention.checks, k.version)
        if detention.goodwill:
            repo.open_review(session, f"trip:{trip.id}", "detention_goodwill",
                             f"{detention.hours:g} h beyond free time but no agreed detention terms: owner decides "
                             "whether to request goodwill", trip.id)
        bill, decision = assemble_bill(session, trip, detention, k, repo.evidence_map(session, trip.id))
        if decision.owner_note:
            repo.open_review(session, f"bill:{bill.id}", "gst_option_invalid", decision.owner_note, trip.id)
        transition(session, trip, TripState.BILLED, f"bill {bill.bill_no}")
        if bill.hold_reason:
            bill.status = "held"
            repo.open_review(session, f"bill:{bill.id}", "bill_held", bill.hold_reason, trip.id)
            return
        run_packet(session, bill, trip, k, gw)


# ---------------------------------------------------------------------------------------------
# loop 3: remittance and deductions
# ---------------------------------------------------------------------------------------------


def process_remittance(document_id: int, sender: str | None = None) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session, span("process_remittance", document_id=document_id):
        doc = session.get(Document, document_id)
        parsed = parse_remittance(doc.text)
        trip = repo.trip_by_lr(session, parsed.lr_no) if parsed.lr_no else None
        bill = session.scalars(select(Bill).where(Bill.bill_no == parsed.bill_no)).first() if parsed.bill_no else None
        if trip is None and bill is not None:
            trip = session.get(Trip, bill.trip_id)
        if bill is None and trip is not None:
            bill = repo.bill_for_trip(session, trip.id)
        if trip is None or bill is None or parsed.problems:
            repo.open_review(session, f"document:{doc.id}", "remittance_unparsed",
                             f"could not match or parse the payment advice: {parsed.problems}", trip.id if trip else None)
            return
        doc.trip_id = trip.id
        token = current_trip_id.set(trip.id)
        try:
            _remittance(session, doc, parsed, trip, bill, k, gw)
        finally:
            current_trip_id.reset(token)


def _remittance(session, doc, parsed, trip: Trip, bill: Bill, k, gw) -> None:
    shipper = session.get(Shipper, trip.shipper_id)
    operator = session.get(Operator, trip.operator_id)
    pay_date = parse_date(parsed.payment_date)
    remittance = Remittance(shipper_id=shipper.id, utr=parsed.utr or "", payment_date=pay_date,
                            gross=parsed.gross or bill.total, net=parsed.net or 0, document_id=doc.id)
    session.add(remittance)
    session.flush()
    for line in parsed.lines:
        session.add(Deduction(remittance_id=remittance.id, bill_id=bill.id, trip_id=trip.id, line_ref=line["line_ref"],
                              reason_text=line["reason"], amount=line["amount"], referenced_lr=line["lr_ref"]))
    session.flush()
    deductions = list(remittance.deductions)
    tds_total = 0
    for d in deductions:
        tag, family, confidence = tag_line(gw, d.reason_text)
        ctx = dctx.build(session, d, k)
        final = engine.refine(tag, family, ctx, k)
        evaluation = engine.evaluate(final, ctx, k)
        d.tag, d.tag_confidence = final, round(confidence, 3)
        d.allowed, d.facts, d.rule_ids = allowed_dicts(evaluation), evaluation.facts, evaluation.legal_basis
        d.knowledge_version = k.version
        repo.save_checks(session, f"deduction:{d.id}", evaluation.checks, k.version)
        for reason in needs_owner(evaluation, k):
            repo.open_review(session, f"deduction:{d.id}", "owner_check", f"{final}: {reason}", trip.id)
        if k.tag(final).get("family") == "tds":
            tds_total += d.amount

    # MSMED: a late payment without s.16 interest is a receivable
    contract = contract_for(session, trip)
    if trip.accepted_on and contract:
        ok, _ = msmed.eligible(operator.udyam_category, operator.udyam_date, trip.accepted_on, k)
        due = msmed.due_date(trip.accepted_on, contract.credit_days, contract.written_agreement, k)
        if ok and pay_date > due:
            interest, _ = msmed.interest(bill.total, due, pay_date, k)
            if interest > 0:
                m = Deduction(remittance_id=remittance.id, bill_id=bill.id, trip_id=trip.id, line_ref="M1",
                              reason_text="MSMED s.16 interest not paid on a late payment", amount=interest)
                session.add(m)
                session.flush()
                ctx = dctx.build(session, m, k)
                ctx.ledger.update({"msmed_interest": interest, "due_date": due.isoformat()})
                ev = engine.evaluate("MSMED_INTEREST_OMITTED", ctx, k)
                m.tag, m.tag_confidence, m.allowed, m.facts = "MSMED_INTEREST_OMITTED", 1.0, allowed_dicts(ev), ev.facts
                m.rule_ids, m.knowledge_version = ev.legal_basis, k.version
                deductions.append(m)

    submitted = bill.submitted_on or bill.bill_date
    session.add(Payment(shipper_id=shipper.id, bill_id=bill.id, paid_on=pay_date, gross=remittance.gross, tds=tds_total,
                        net=remittance.net, days_to_pay=(pay_date - submitted).days))
    bill.status = "paid"
    real = [d for d in deductions if d.line_ref != "M1"]
    transition(session, trip, TripState.SHORT_PAID if real else TripState.PAID, f"remittance {remittance.utr}")
    needs_reply = [d for d in deductions if any(a["verdict"] in ("contest", "partial", "follow_up") for a in d.allowed)]
    disputed = any(d.line_ref != "M1" for d in needs_reply)  # the deduction case takes over the overdue one
    cases.close_on_payment(session, trip, remittance.utr, pay_date, disputed)
    if not needs_reply:
        for d in deductions:
            d.verdict = d.allowed[0]["verdict"] if d.allowed else "review"
            if d.verdict == "review":
                repo.open_review(session, f"deduction:{d.id}", "deduction_review", d.tag or "", trip.id)
        if not real:
            transition(session, trip, TripState.CLOSED, "paid in full")
        return
    message = run_deduction(session, remittance, deductions, k, gw)
    if message is not None:
        transition(session, trip, TripState.DISPUTED, "deductions contested")


# ---------------------------------------------------------------------------------------------
# Form 168: TDS reconciliation (the clerk uploads the annual tax statement)
# ---------------------------------------------------------------------------------------------


def process_form168(document_id: int) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session, span("process_form168", document_id=document_id):
        doc = session.get(Document, document_id)
        operator = session.scalars(select(Operator).order_by(Operator.id)).first()
        parsed = form168.parse(doc.text)
        if parsed.problems:
            repo.open_review(session, f"document:{doc.id}", "form168_unparsed",
                             f"Form 168 not read: {'; '.join(parsed.problems)[:300]}", None)
            if not parsed.rows:
                return
        ev = session.scalars(select(Evidence).where(Evidence.document_id == doc.id)).first()
        stored = form168.store(session, operator.id, parsed, ev.id if ev else None, clock.now().date())
        results = form168.reconcile(session, stored, k, clock.now().date())
        stored.data = {**stored.data, "reconciliation": [r.as_dict() for r in results]}
        for result in results:
            if result.status != "shortfall":
                continue
            line = form168.shortfall_line(session, result)
            if line is None:
                continue
            ctx = dctx.build(session, line, k)
            evaluation = engine.evaluate("TDS_NOT_IN_168", ctx, k)
            line.tag, line.tag_confidence, line.allowed = "TDS_NOT_IN_168", 1.0, allowed_dicts(evaluation)
            line.facts, line.rule_ids, line.knowledge_version = evaluation.facts, evaluation.legal_basis, k.version
            repo.save_checks(session, f"deduction:{line.id}", evaluation.checks, k.version)
            token = current_trip_id.set(line.trip_id)
            try:
                run_deduction(session, result.remittance, [line], k, gw)
            finally:
                current_trip_id.reset(token)


# ---------------------------------------------------------------------------------------------
# follow-ups
# ---------------------------------------------------------------------------------------------


def shipper_reply(provider_message_id: str) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session:
        msg = session.get(InboundMessage, provider_message_id)
        shipper = repo.shipper_by_phone(session, msg.sender)
        safe, verdict, _ = guard_mod.check(gw, msg.text or "")
        if not safe:
            repo.open_review(session, f"inbound:{msg.provider_message_id}", "unsafe_inbound",
                             f"guard: {verdict}; not passed to any agent", msg.trip_id)
            return
        case = None
        # 1. WhatsApp context: the message this reply quotes
        if msg.context_id:
            quoted = session.scalars(select(Message).where(Message.provider_message_id == msg.context_id)).first()
            case = session.get(Case, quoted.case_id) if quoted and quoted.case_id else None
        # 2. an LR number in the reply text (webhook linked msg.trip_id)
        if case is None and msg.trip_id:
            case = session.scalars(select(Case).where(Case.trip_id == msg.trip_id, Case.status == "open")
                                   .order_by(Case.id.desc())).first()
        # 3. the last case message we sent to this contact
        if case is None:
            last_sent = session.scalars(select(Message).where(
                Message.direction == "out", Message.to == msg.sender, Message.state == MessageState.SENT,
                Message.case_id.is_not(None)).order_by(Message.sent_at.desc(), Message.id.desc())).first()
            case = session.get(Case, last_sent.case_id) if last_sent else None
        if case is None or case.status != "open":
            case = session.scalars(select(Case).where(Case.shipper_id == shipper.id, Case.status == "open")
                                   .order_by(Case.id.desc())).first()
        session.add(Message(direction="in", to=msg.sender, audience="shipper", template=msg.text or "", text=msg.text or "",
                            loop="reply", state="received", case_id=case.id if case else None, trip_id=case.trip_id if case else None))
        if case is None:
            repo.open_review(session, f"inbound:{msg.provider_message_id}", "reply_without_case", (msg.text or "")[:300], None)
            return
        label, p = reply_class(gw, to_english(gw, msg.text or "", None))
        repo.append_history(case, {"ts": clock.now().isoformat(), "reply": label, "p": round(p, 2), "text": (msg.text or "")[:300]})
        run_followup(session, case, k, gw, reply_class=label)


def followup_due(case_id: int) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session:
        case = session.get(Case, case_id)
        if case and case.status == "open":
            run_followup(session, case, k, gw, reply_class=None)


def claim_interest(*, case_id: int | None = None, bill_id: int | None = None) -> int | None:
    """The owner's click: draft an s.16 interest notice for a case or a bill (late-paid or overdue).
    Returns the draft's message id; None when nothing is claimable (a review item says why)."""
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session:
        if case_id is not None:
            case = session.get(Case, case_id)
        else:
            bill = session.get(Bill, bill_id)
            trip = session.get(Trip, bill.trip_id)
            case = session.scalars(select(Case).where(Case.trip_id == trip.id, Case.status == "open")
                                   .order_by(Case.id.desc())).first()
            if case is None:
                m1 = session.scalars(select(Deduction).where(Deduction.trip_id == trip.id,
                                                             Deduction.tag == "MSMED_INTEREST_OMITTED")).all()
                case = Case(shipper_id=trip.shipper_id, trip_id=trip.id, amount=0, stage="new",
                            deduction_ids=[d.id for d in m1], next_action_at=None,
                            history=[{"ts": clock.now().isoformat(), "event": "owner claims s.16 interest"}])
                session.add(case)
                session.flush()
        token = current_trip_id.set(case.trip_id)
        try:
            message = run_followup(session, case, k, gw, claim_interest=True)
        finally:
            current_trip_id.reset(token)
        return message.id if message else None


def open_overdue_case(bill_id: int) -> None:
    with session_scope() as session:
        bill = session.get(Bill, bill_id)
        trip = session.get(Trip, bill.trip_id)
        exists = session.scalars(select(Case).where(Case.trip_id == trip.id, Case.status == "open")).first()
        if exists:
            return
        case = Case(shipper_id=trip.shipper_id, trip_id=trip.id, amount=bill.total, stage="new",
                    next_action_at=clock.now(), history=[{"ts": clock.now().isoformat(), "event": "bill overdue"}])
        session.add(case)
        session.flush()
        case_id = case.id
    dispatch("followup_due", {"case_id": case_id}, key=f"followup:{case_id}:{clock.now().date()}")


def redraft(message_id: int) -> None:
    k, gw = get_knowledge(), get_gateway()
    with session_scope() as session:
        message = session.get(Message, message_id)
        feedback = "; ".join(message.problems or [])
        case = session.get(Case, message.case_id) if message.case_id else None
        if case is not None and case.status != "open" and message.loop in ("followup", "deduction"):
            return  # the case was closed (paid, waived, settled): nothing to redraft
        if message.loop == "followup" and message.case_id:
            run_followup(session, session.get(Case, message.case_id), k, gw, feedback=feedback)
        elif message.loop == "pod_gate" and message.trip_id:
            run_pod_gate(session, session.get(Trip, message.trip_id), k, gw, [feedback], feedback=feedback)
        elif message.loop == "deduction" and message.case_id:
            case = session.get(Case, message.case_id)
            deds = [session.get(Deduction, i) for i in case.deduction_ids]
            case.status = "superseded"
            run_deduction(session, deds[0].remittance, list(deds[0].remittance.deductions), k, gw, feedback=feedback)
        elif message.loop == "bill" and message.trip_id:
            run_packet(session, repo.bill_for_trip(session, message.trip_id), session.get(Trip, message.trip_id), k, gw,
                       feedback=feedback)


HANDLERS = {
    "process_inbound": process_inbound,
    "verify_pod": verify_pod,
    "build_bill": build_bill,
    "refresh_bill": refresh_bill,
    "process_remittance": process_remittance,
    "process_form168": process_form168,
    "shipper_reply": shipper_reply,
    "followup_due": followup_due,
    "open_overdue_case": open_overdue_case,
    "redraft": redraft,
}

__all__ = ["HANDLERS", "MessageState", "timedelta"]
