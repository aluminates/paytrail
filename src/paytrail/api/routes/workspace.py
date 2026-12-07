"""The owner's workspace: one overview, the trip story, and the mock WhatsApp conversations.
Everything is computed from the database; labels come from knowledge/labels.yaml."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from sqlalchemy import select

from paytrail.billing.bill import contract_for
from paytrail.db import repositories as repo
from paytrail.db.models import (
    Bill,
    Case,
    CheckResult,
    Deduction,
    Document,
    Driver,
    Evidence,
    ExtractedField,
    InboundMessage,
    Message,
    Operator,
    Payment,
    Remittance,
    ReviewItem,
    Shipper,
    Trip,
    TripEvent,
)
from paytrail.db.session import session_scope
from paytrail.domain import clock
from paytrail.domain.money import inr
from paytrail.knowledge import get_knowledge
from paytrail.settings import get_settings
from paytrail.verify.msmed import due_date

router = APIRouter(tags=["workspace"])

PENDING_POD = ("delivered", "pod_retake")
DOC_ROLE = {"lr": "lr_image", "eway_bill": "ewb_image", "invoice": "invoice_image", "pod": "pod_image",
            "gate_pass": "gate_pass_image", "weighbridge": "weighbridge_image", "remittance": "remittance_image"}
PHOTO_ROLES = ("lr_image", "ewb_image", "invoice_image", "pod_image", "gate_pass_image", "weighbridge_image",
               "remittance_image", "declaration_image")


def _labels() -> dict[str, Any]:
    return get_knowledge().labels


def tag_label(tag: str | None) -> str:
    return _labels()["tags"].get(tag or "", tag or "Not yet classified")


def verdict_label(verdict: str | None, amount: int) -> str:
    text = _labels()["verdicts"].get(verdict or "review", verdict or "")
    return text.replace("{amount}", inr(amount))


def deduction_sentence(d: Deduction) -> str:
    """'Wrong TDS deducted (...): we're asking for ₹760 back'."""
    return f"{tag_label(d.tag)}: {verdict_label(d.verdict, d.contest_amount)}"


def review_text(r: ReviewItem) -> str:
    """Plain sentence for a review item; a deduction check adds the verifier's reason without the internal tag."""
    reasons = _labels()["review_reasons"]
    text = reasons.get(r.reason, reasons["default"])
    if r.reason in ("owner_check", "deduction_review") and ": " in (r.detail or ""):
        tag, _, why = r.detail.partition(": ")
        plain = _labels()["owner_check_why"]
        why = plain.get(why, plain["judgement"] if why.startswith("judgement") else why)
        return f"{tag_label(tag)}: {why}." if tag in _labels()["tags"] else f"{text} {r.detail}"
    return text


def stage(trip: Trip) -> str:
    return _labels()["trip_stages"].get(trip.state, trip.state)


def media_url(sha: str | None) -> str | None:
    return f"/api/media/{sha}" if sha else None


def _trip_brief(s, trip: Trip | None) -> dict[str, Any]:
    if trip is None:
        return {}
    return {"trip_id": trip.id, "trip": trip.code, "lr_no": trip.lr_no, "route": trip.route,
            "shipper": s.get(Shipper, trip.shipper_id).name}


def _due(s, trip: Trip, k) -> date | None:
    contract = contract_for(s, trip)
    if not trip.accepted_on or contract is None:
        return None
    return due_date(trip.accepted_on, contract.credit_days, contract.written_agreement, k)


def field_sources(s, trip_id: int) -> list[dict[str, Any]]:
    """Every extracted field with the document and photo it came from."""
    out = []
    for doc in s.scalars(select(Document).where(Document.trip_id == trip_id).order_by(Document.id)).all():
        for f in s.scalars(select(ExtractedField).where(ExtractedField.document_id == doc.id).order_by(ExtractedField.id)):
            out.append({"name": f.name, "value": f.value, "confidence": f.confidence, "document_id": doc.id,
                        "doc_type": doc.doc_type, "media_url": media_url(doc.media_sha256),
                        "doc_label": _labels()["documents"].get(DOC_ROLE.get(doc.doc_type, ""), doc.doc_type)})
    return out


def documents_present(s, trip_id: int) -> list[str]:
    roles = {(e.data or {}).get("role") for e in s.scalars(select(Evidence).where(Evidence.trip_id == trip_id))}
    return [r for r in PHOTO_ROLES if r in roles]


# ---------------------------------------------------------------------------------------------
# overview
# ---------------------------------------------------------------------------------------------


def _attention(s, k) -> list[dict[str, Any]]:
    cap = int(k.agents["review"]["max_auto_contest_inr"]) * 100
    loops = _labels()["loops"]
    cards: list[tuple[int, dict[str, Any]]] = []
    for m in s.scalars(select(Message).where(Message.direction == "out",
                                             Message.state.in_(["blocked", "awaiting_approval"]))).all():
        trip = s.get(Trip, m.trip_id) if m.trip_id else None
        what = loops.get(m.loop, m.loop)
        if m.state == "blocked":
            rank, text, action = 0, f"{what} was stopped by a check: {'; '.join(m.problems or [])[:140]}", "Review"
        elif m.guard_warning:
            rank, text, action = 1, f"{what} needs a careful read: the safety check left a warning.", "Approve"
        elif m.loop in ("deduction", "followup") and m.max_amount > cap:
            rank, text, action = 2, f"{what} asks for {inr(m.max_amount)}: open the evidence, then approve.", "Approve"
        else:
            rank, text, action = 3, f"{what} is ready to send" + (f" ({inr(m.max_amount)})." if m.max_amount else "."), "Approve"
        cards.append((rank, {**_trip_brief(s, trip), "text": text, "action": action, "message_id": m.id,
                             "screen": "approvals"}))
    waiting_trips = {c["trip_id"] for _, c in cards if c.get("trip_id")}
    for trip in s.scalars(select(Trip).where(Trip.state == "pod_retake")).all():
        if trip.id in waiting_trips:
            continue  # its retake request is already a card above
        cards.append((4, {**_trip_brief(s, trip), "text": f"The POD failed a check (retake {trip.pod_retakes}). "
                                                          "Waiting for the driver's new photo.", "action": "Open trip",
                          "screen": "trip"}))
    for case in s.scalars(select(Case).where(Case.status == "open")).all():
        reply = next((h for h in reversed(case.history or []) if h.get("reply")), None)
        if reply:
            trip = s.get(Trip, case.trip_id) if case.trip_id else None
            said = _labels()["reply_classes"].get(reply["reply"], "replied")
            cards.append((5, {**_trip_brief(s, trip), "text": f"The shipper {said} about {inr(case.amount)}.", "action": "Open trip",
                              "screen": "trip"}))
    today = clock.now().date()
    for bill in s.scalars(select(Bill).where(Bill.status == "submitted")).all():
        trip = s.get(Trip, bill.trip_id)
        due = _due(s, trip, k)
        if due and due < today:
            cards.append((6, {**_trip_brief(s, trip), "text": f"Bill {bill.bill_no} for {inr(bill.total)} is "
                                                              f"{(today - due).days} days past the MSME due date.",
                              "action": "Open trip", "screen": "trip"}))
    for r in s.scalars(select(ReviewItem).where(ReviewItem.status == "open")).all():
        trip = s.get(Trip, r.trip_id) if r.trip_id else None
        cards.append((7, {**_trip_brief(s, trip), "text": review_text(r), "action": "Review",
                          "screen": "trip" if trip else "recovery", "reason": r.reason}))
    cards.sort(key=lambda c: c[0])
    return [c for _, c in cards[:6]]


def _activity(s) -> list[dict[str, Any]]:
    steps = _labels()["steps"]
    rows = s.scalars(select(TripEvent).where(TripEvent.type == "state_changed").order_by(TripEvent.ts.desc(),
                                                                                       TripEvent.id.desc())).all()
    by_trip: dict[int, list[TripEvent]] = {}
    order: list[int] = []
    for e in rows:
        if e.trip_id not in by_trip:
            if len(order) == 10:
                continue
            order.append(e.trip_id)
            by_trip[e.trip_id] = []
        if len(by_trip[e.trip_id]) < 3:
            by_trip[e.trip_id].append(e)
    out = []
    for trip_id in order:
        trip = s.get(Trip, trip_id)
        shipper = s.get(Shipper, trip.shipper_id).name
        chain = [steps.get((e.data or {}).get("to"), (e.data or {}).get("to", "")).replace("{shipper}", shipper)
                 for e in reversed(by_trip[trip_id])]
        out.append({"trip_id": trip_id, "trip": trip.code, "lr_no": trip.lr_no, "ts": by_trip[trip_id][0].ts,
                    "line": f"LR {trip.lr_no} · " + " → ".join(chain)})
    return out


@router.get("/overview")
def overview() -> dict[str, Any]:
    k = get_knowledge()
    s_ = get_settings()
    with session_scope() as s:
        operator = s.scalars(select(Operator)).first()
        now = clock.now()
        submitted = s.scalars(select(Bill).where(Bill.status == "submitted")).all()
        open_cases = s.scalars(select(Case).where(Case.status == "open")).all()
        disputed = sum(c.amount for c in open_cases)
        awaiting = s.scalars(select(Message).where(Message.direction == "out",
                                                   Message.state == "awaiting_approval")).all()
        pending_pods = s.scalars(select(Trip).where(Trip.state.in_(PENDING_POD))).all()
        deduction_reviews = s.scalars(select(ReviewItem).where(ReviewItem.status == "open",
                                                               ReviewItem.reason == "deduction_review")).all()
        month_start = now.date().replace(day=1)
        paid_month = sum(r.net for r in s.scalars(select(Remittance).where(Remittance.payment_date >= month_start)))
        detention = sum(line.amount for b in s.scalars(select(Bill).where(Bill.status.in_(["submitted", "paid"])))
                        for line in b.lines if line.kind == "detention")
        won = sum(d.contest_amount for c in s.scalars(select(Case).where(Case.status.in_(["settled", "paid"])))
                  for d in (s.get(Deduction, i) for i in c.deduction_ids or []) if d)
        at_risk = 0
        for bill in submitted:
            due = _due(s, s.get(Trip, bill.trip_id), k)
            if due and due < now.date():
                at_risk += bill.total
        hour = now.hour
        part = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"
        owner = (operator.name.split()[0] if operator else "")
        return {
            "operator": operator.name if operator else "",
            "demo_mode": s_.whatsapp_provider == "mock",
            "greeting": f"Good {part}, {owner}. Here's where your money stands.",
            "tiles": {
                "outstanding": {"amount": sum(b.total for b in submitted) + disputed, "count": len(submitted) + len(open_cases),
                                "detail": f"{len(submitted)} bills unpaid · {inr(disputed)} under dispute"},
                "awaiting_approval": {"count": len(awaiting)},
                "pending_pods": {"count": len(pending_pods)},
                "disputes": {"count": len(open_cases) + len(deduction_reviews)},
            },
            "attention": _attention(s, k),
            "money": {"paid_this_month": paid_month, "recovered": detention + won, "detention_claimed": detention,
                      "deductions_won": won, "at_risk": at_risk},
            "activity": _activity(s),
        }


# ---------------------------------------------------------------------------------------------
# trip list and story
# ---------------------------------------------------------------------------------------------


@router.get("/trip-list")
def trip_list() -> list[dict[str, Any]]:
    with session_scope() as s:
        out = []
        for t in s.scalars(select(Trip).order_by(Trip.id)).all():
            bill = repo.bill_for_trip(s, t.id)
            out.append({**_trip_brief(s, t), "id": t.id, "stage": stage(t), "state": t.state,
                        "documents": documents_present(s, t.id), "bill_total": bill.total if bill else None,
                        "open_reviews": len(s.scalars(select(ReviewItem).where(ReviewItem.trip_id == t.id,
                                                                               ReviewItem.status == "open")).all())})
        return out


def _evidence_item(e: Evidence) -> dict[str, Any]:
    role = (e.data or {}).get("role", e.source)
    docs = _labels()["documents"]
    kind = "voice" if e.source == "voice_note" else "photo" if e.source == "photo" else e.source
    label = docs.get(role) or ("Voice note" if kind == "voice" else "Driver message" if e.source == "message" else role)
    item = {"id": e.id, "label": label, "role": role, "kind": kind, "ts": e.ts, "text": (e.quoted_text or "")[:300],
            "media_url": media_url(e.media_sha256)}
    if kind == "voice":
        item.update(voice_details(e))
    return item


def voice_details(e: Evidence) -> dict[str, Any]:
    """What the voice note said: transcript in the original script, English, and the intent we read."""
    data = e.data or {}
    intent = data.get("intent") or (data.get("role", "").removeprefix("voice_") or None)
    return {"transcript": data.get("transcript") or "", "english": data.get("english") or e.quoted_text or "",
            "language": data.get("language"), "intent": None if intent == "other" else intent,
            "mp3_url": f"/api/media/{e.media_sha256}/mp3" if e.media_sha256 else None}


def _message_item(s, m: Message) -> dict[str, Any]:
    attached = [s.get(Evidence, a) for a in m.attachments or []]
    return {"id": m.id, "loop": m.loop, "state": m.state, "to": m.audience, "language": m.language, "text": m.text,
            "gloss_en": m.gloss_en, "approved_by": m.approved_by, "sent_at": m.sent_at, "created_at": m.created_at,
            "problems": m.problems, "guard_warning": m.guard_warning,
            "attachments": [_evidence_item(e) for e in attached if e],
            "reasons": (m.facts or {}).get("_tailoring", []), "history": m.history or []}


def _step(key: str, title: str, status: str, ts: Any = None, **body: Any) -> dict[str, Any]:
    return {"key": key, "title": title, "status": status, "ts": ts, **body}


@router.get("/trips/{trip_id}/story")
def trip_story(trip_id: int) -> dict[str, Any]:
    k = get_knowledge()
    with session_scope() as s:
        t = s.get(Trip, trip_id)
        if t is None:
            raise HTTPException(404)
        evidence = s.scalars(select(Evidence).where(Evidence.trip_id == t.id).order_by(Evidence.ts, Evidence.id)).all()
        received = [_evidence_item(e) for e in evidence if e.source in ("photo", "voice_note", "message")]
        fields = field_sources(s, t.id)
        checks = s.scalars(select(CheckResult).where(CheckResult.subject == f"trip:{t.id}").order_by(CheckResult.id)).all()
        messages = s.scalars(select(Message).where(Message.trip_id == t.id, Message.direction == "out")
                             .order_by(Message.id)).all()
        bills = s.scalars(select(Bill).where(Bill.trip_id == t.id).order_by(Bill.id)).all()
        bill = bills[-1] if bills else None
        deductions = s.scalars(select(Deduction).where(Deduction.trip_id == t.id).order_by(Deduction.id)).all()
        payments = s.scalars(select(Payment).where(Payment.bill_id.in_([b.id for b in bills]), Payment.historical.is_(False))
                             .order_by(Payment.paid_on)).all() if bills else []
        cases = s.scalars(select(Case).where(Case.trip_id == t.id).order_by(Case.id)).all()
        replies = s.scalars(select(InboundMessage).where(InboundMessage.trip_id == t.id, InboundMessage.text.is_not(None),
                                                         InboundMessage.media_sha256.is_(None))
                            .order_by(InboundMessage.received_at)).all()
        reviews = s.scalars(select(ReviewItem).where(ReviewItem.trip_id == t.id)).all()

        steps = []
        steps.append(_step("documents", "Documents received", "done" if received else "waiting",
                           received[0]["ts"] if received else None, items=received))
        steps.append(_step("fields", "Fields read", "done" if fields else "waiting", items=fields))
        latest: dict[tuple[str, str], CheckResult] = {}
        for c in checks:  # checks are re-run as documents arrive: keep the latest of each
            latest.pop((c.rule_id, c.detail), None)
            latest[(c.rule_id, c.detail)] = c
        checks = list(latest.values())
        failed = [c for c in checks if c.outcome in ("fail", "review")]
        resolved = t.state not in ("review", "pod_retake", "delivered")  # an earlier failure was fixed (e.g. a retake)
        steps.append(_step("verified", "Checked", "problem" if failed and not resolved else "done" if checks else "waiting",
                           items=[{"ok": c.outcome in ("pass", "info"), "outcome": c.outcome,
                                   "text": c.detail + (" (fixed later)" if resolved and c in failed else ""),
                                   "rule_id": c.rule_id} for c in checks]))
        retakes = [m for m in messages if m.loop == "pod_gate"]
        if retakes or t.pod_retakes:
            passed = t.state not in ("pod_retake", "delivered", "review")
            steps.append(_step("retake", "Retake requested" + (" → retake passed" if passed else ""),
                               "done" if passed else "waiting", retakes[0].created_at if retakes else None,
                               messages=[_message_item(s, m) for m in retakes]))
        if bill:
            sheet = [a for m in messages if m.loop == "bill" for a in (m.attachments or [])
                     if (s.get(Evidence, a).data or {}).get("role") == "timestamp_sheet"]
            steps.append(_step("bill", f"Bill generated · {bill.bill_no}", "problem" if bill.status == "held" else "done",
                               bill.bill_date, bill={
                                   "id": bill.id, "bill_no": bill.bill_no, "status": bill.status, "total": bill.total,
                                   "tax_mode": bill.tax_mode, "tax_note": bill.tax_note, "hold_reason": bill.hold_reason,
                                   "html_url": f"/api/bills/{bill.id}/html", "versions": [b.bill_no for b in bills],
                                   "timestamp_sheet": [_evidence_item(s.get(Evidence, a)) for a in dict.fromkeys(sheet)],
                                   "lines": [{"kind": line.kind, "description": line.description, "amount": line.amount,
                                              "evidence": [_evidence_item(s.get(Evidence, e)) for e in line.evidence_ids or []
                                                           if s.get(Evidence, e)]} for line in bill.lines]}))
            sent = [m for m in messages if m.loop == "bill"]
            latest = sent[-1] if sent else None
            steps.append(_step("sent", f"Sent to {s.get(Shipper, t.shipper_id).name}",
                               "done" if latest and latest.state == "sent" else "waiting",
                               latest.sent_at if latest else None, messages=[_message_item(s, m) for m in sent]))
        for p in payments:
            lines = [d for d in deductions if d.bill_id == p.bill_id and d.line_ref != "M1"]
            steps.append(_step("payment", "Payment received" + (" (short)" if lines else " in full"), "done", p.paid_on,
                               payment={"gross": p.gross, "net": p.net, "days_to_pay": p.days_to_pay,
                                        "deductions": [{"line": d.line_ref, "reason": d.reason_text, "amount": d.amount,
                                                        "label": tag_label(d.tag), "tag": d.tag} for d in lines]}))
        if deductions or cases:
            disputes = [m for m in messages if m.loop in ("deduction", "followup", "reply")]
            steps.append(_step("recovery", "Recovery", "done" if all(c.status != "open" for c in cases) else "waiting",
                               items=[{"line": d.line_ref, "amount": d.amount, "sentence": deduction_sentence(d),
                                       "tag": d.tag, "verdict": d.verdict, "contest_amount": d.contest_amount,
                                       "bill_id": d.bill_id} for d in deductions],
                               messages=[_message_item(s, m) for m in disputes],
                               replies=[{"ts": m.received_at, "text": m.text} for m in replies],
                               cases=[{"id": c.id, "status": c.status, "stage": _labels()["case_stages"].get(c.stage, c.stage),
                                       "amount": c.amount} for c in cases]))
        nxt, action = _next(s, t, messages, cases, reviews, k)
        return {"trip": {**_trip_brief(s, t), "id": t.id, "vehicle_no": t.vehicle_no, "goods": t.goods,
                         "stage": stage(t), "state": t.state,
                         "driver": (s.get(Driver, t.driver_id).name if t.driver_id else None)},
                "steps": steps, "next": nxt, "action": action, "fields": fields,
                "reviews": [{"id": r.id, "status": r.status, "reason": r.reason, "text": review_text(r),
                             "detail": r.detail} for r in reviews]}


def _next(s, t: Trip, messages: list[Message], cases: list[Case], reviews: list[ReviewItem], k) -> tuple[str, dict | None]:
    waiting = [m for m in messages if m.state == "awaiting_approval"]
    if waiting:
        return "A draft is waiting for your approval.", {"label": "Approve", "screen": "approvals", "message_id": waiting[-1].id}
    blocked = [m for m in messages if m.state == "blocked"]
    if blocked:
        return "A draft was stopped by a check. Read it and fix or reject it.", {"label": "Review", "screen": "approvals",
                                                                               "message_id": blocked[-1].id}
    open_reviews = [r for r in reviews if r.status == "open"]
    if open_reviews:
        return _labels()["review_reasons"].get(open_reviews[0].reason, "Needs your look."), {"label": "Review",
                                                                                              "screen": "trip"}
    if t.state == "pod_retake":
        return "Waiting for the driver's new POD photo.", None
    if any(c.status == "open" for c in cases):
        return "Waiting for the shipper's reply; the next reminder goes out automatically.", None
    bill = repo.bill_for_trip(s, t.id)
    if bill and bill.status == "submitted":
        due = _due(s, t, k)
        return (f"Waiting for payment (MSME due date {due:%d %b %Y})." if due else "Waiting for payment."), None
    if t.state in ("paid", "closed") or (bill and bill.status == "paid"):
        return "Paid. Nothing to do.", None
    return "Nothing to do yet: the trip is moving.", None


# ---------------------------------------------------------------------------------------------
# mock WhatsApp: the conversations per contact
# ---------------------------------------------------------------------------------------------


@router.get("/whatsapp")
def whatsapp() -> list[dict[str, Any]]:
    """Messages in (webhook) and out (mock provider log) grouped by contact, oldest first."""
    settings = get_settings()
    with session_scope() as s:
        names: dict[str, tuple[str, str]] = {settings.owner_phone: ("Owner", "owner")}
        for d in s.scalars(select(Driver)):
            names[d.phone] = (d.name, "driver")
        for sh in s.scalars(select(Shipper)):
            names[sh.contact_phone] = (f"{sh.contact_name} · {sh.name}", "shipper")
        chats: dict[str, list[dict[str, Any]]] = {}
        voices = {e.media_sha256: e for e in s.scalars(select(Evidence).where(Evidence.source == "voice_note"))}
        for m in s.scalars(select(InboundMessage).order_by(InboundMessage.received_at)):
            if m.sender == "clerk":
                continue
            item = {"dir": "in", "ts": m.received_at.isoformat(), "kind": m.kind, "text": m.text or "",
                    "media_url": media_url(m.media_sha256)}
            if m.media_sha256 in voices:
                item.update(kind="audio", **voice_details(voices[m.media_sha256]))
            chats.setdefault(m.sender, []).append(item)
    log = settings.runs_dir / "whatsapp_outbox.jsonl"
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            chats.setdefault(row["to"], []).append({"dir": "out", "ts": row["ts"], "kind": row["type"],
                                                    "text": row.get("text", ""), "buttons": row.get("buttons"),
                                                    "attachments": row.get("attachments") or []})
    out = []
    for phone, items in chats.items():
        name, role = names.get(phone, (phone, "unknown"))
        items.sort(key=lambda x: str(x["ts"]))
        out.append({"phone": phone, "name": name, "role": role, "messages": items})
    order = {"driver": 0, "shipper": 1, "owner": 2}
    out.sort(key=lambda c: (order.get(c["role"], 3), c["name"]))
    return out


# ---------------------------------------------------------------------------------------------
# submit a document for a trip (same webhook path as a WhatsApp photo from the trip's driver)
# ---------------------------------------------------------------------------------------------

SUBMIT_TYPES = {"pod": "POD", "lr": "LR", "invoice": "Invoice", "eway_bill": "E-way bill", "remittance": "Payment advice"}
SAMPLE_HINTS = {"pod_1_no_stamp": "POD without a stamp", "pod_2_retake": "Stamped POD (retake)", "pod_1_faint_stamp":
                "POD with a faint stamp", "pod": "POD", "lr": "LR (bilty)", "ewb": "E-way bill", "invoice": "Invoice",
                "remittance": "Payment advice"}
SAMPLE_TYPE = {"pod": "pod", "lr": "lr", "ewb": "eway_bill", "invoice": "invoice", "remittance": "remittance"}


def _gold_folder(trip: Trip):
    folder = get_settings().data_dir / "gold" / "trips" / trip.code
    return folder if folder.exists() else None


@router.get("/trips/{trip_id}/samples")
def samples(trip_id: int) -> list[dict[str, Any]]:
    """Gold photos of this trip the demo can send (mock SIE reads them exactly)."""
    with session_scope() as s:
        trip = s.get(Trip, trip_id)
        if trip is None:
            raise HTTPException(404)
        folder = _gold_folder(trip)
    if folder is None:
        return []
    out = []
    for f in sorted(folder.glob("*.jpg")):
        kind = SAMPLE_TYPE.get(f.stem.split("_")[0])
        if kind:
            out.append({"name": f.name, "label": SAMPLE_HINTS.get(f.stem, SAMPLE_HINTS.get(f.stem.split("_")[0], f.stem)),
                        "doc_type": kind})
    if trip.code == "T14":
        for x in out:
            if x["doc_type"] == "pod":
                x["label"] = "POD showing a different LR"
    return out


@router.post("/trips/{trip_id}/submit")
async def submit(trip_id: int, doc_type: str = Form(...), sample: str | None = Form(None),
                 file: UploadFile | None = File(None)) -> dict[str, Any]:
    import base64

    from paytrail.channel.mock_whatsapp import parse_mock_payload
    from paytrail.channel.webhook import ingest
    from paytrail.storage.media import sha256

    if doc_type not in SUBMIT_TYPES:
        raise HTTPException(422, f"doc_type must be one of {sorted(SUBMIT_TYPES)}")
    with session_scope() as s:
        trip = s.get(Trip, trip_id)
        if trip is None:
            raise HTTPException(404)
        driver = s.get(Driver, trip.driver_id) if trip.driver_id else None
        sender = driver.phone if driver else get_settings().owner_phone
        if doc_type == "remittance":  # a payment advice comes from the shipper's accounts team
            sender = s.get(Shipper, trip.shipper_id).contact_phone
        lr_no, folder = trip.lr_no, _gold_folder(trip)
    if sample:
        path = (folder / sample) if folder else None
        if path is None or path.parent != folder or not path.exists():
            raise HTTPException(404, "no such sample for this trip")
        data, mime, name = path.read_bytes(), "image/jpeg", path.name
    elif file is not None:
        data, mime, name = await file.read(), file.content_type or "image/jpeg", file.filename or "upload.jpg"
    else:
        raise HTTPException(422, "upload a photo or pick a sample")
    now = clock.now()
    payload = {"id": f"wamid.dashboard.{trip_id}.{now.timestamp()}", "from": sender, "type": "image", "ts": now.isoformat(),
               "media_b64": base64.b64encode(data).decode(), "mime": mime, "filename": name,
               "text": "Payment advice" if doc_type == "remittance" else f"{SUBMIT_TYPES[doc_type]} LR {lr_no}"}
    from starlette.concurrency import run_in_threadpool

    accepted = await run_in_threadpool(ingest, parse_mock_payload(payload))  # live reading takes seconds
    with session_scope() as s:
        doc = s.scalars(select(Document).where(Document.media_sha256 == sha256(data)).order_by(Document.id.desc())).first()
        read_as = doc.doc_type if doc else None
    mock = get_settings().sie_mode != "live"
    if mock and read_as in (None, "unknown"):
        note = ("Demo mode reads the sample documents. Add an SIE key in .env to read your own photos. "
                "Your photo is saved as evidence and waits in the review queue.")
    elif read_as in (None, "unknown"):
        note = "The photo couldn't be read clearly; it is saved and waits in the review queue."
    else:
        label = _labels()["documents"].get(DOC_ROLE.get(read_as, ""), read_as.replace("_", " "))
        note = f"Received and read as {label}. See the trip story for the checks."
    return {"accepted": accepted, "read_as": read_as, "note": note, "demo_mode": mock}
