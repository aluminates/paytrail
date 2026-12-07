"""End to end through the webhook path, offline: intake -> read -> verify -> agents -> outbox."""

import pytest
from sqlalchemy import select


def _run(env, trips, approve=True):
    from data.generate.load import load
    from sim.timelapse import replay

    load(env["seed"])
    return replay(trips, approve=approve, gold=env["gold"])


def test_pod_retake_loop(env):
    from paytrail.db.models import Message, Trip
    from paytrail.db.session import session_scope

    _run(env, ["T11"])
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T11")).one()
        pod_msgs = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "pod_gate")).all()
        assert len(pod_msgs) == 1 and pod_msgs[0].state == "sent"
        assert "{{fact:lr_no}}" in pod_msgs[0].template and "4511" in pod_msgs[0].text
        assert trip.pod_retakes == 1 and trip.accepted_on is not None


def test_detention_is_billed_and_contested(env):
    from paytrail.db import repositories as repo
    from paytrail.db.models import Deduction, Trip
    from paytrail.db.session import session_scope

    _run(env, ["T17"])
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T17")).one()
        bill = repo.bill_for_trip(s, trip.id)
        det = [line for line in bill.lines if line.kind == "detention"]
        assert det and det[0].amount == 300_000 and len(det[0].evidence_ids) >= 2
        d = s.scalars(select(Deduction).where(Deduction.trip_id == trip.id)).one()
        assert d.tag == "DETENTION_DISALLOWED" and d.verdict == "contest" and d.contest_amount == 300_000


def test_nothing_is_sent_without_approval(env):
    from paytrail.db.models import Message
    from paytrail.db.session import session_scope

    _run(env, ["T20", "T24"], approve=False)
    with session_scope() as s:
        out = s.scalars(select(Message).where(Message.direction == "out")).all()
        assert out, "drafts should exist"
        assert all(m.state != "sent" for m in out)
        assert any(m.state == "awaiting_approval" for m in out)


def test_high_value_dispute_needs_evidence_opened(env):
    from paytrail.db.models import Message
    from paytrail.db.session import session_scope
    from paytrail.knowledge import get_knowledge
    from paytrail.outbox import outbox
    from paytrail.read.sie_client import get_gateway

    _run(env, ["T24"], approve=False)
    with session_scope() as s:
        draft = s.scalars(select(Message).where(Message.loop == "deduction")).first()
        draft.max_amount = 2_000_000  # pretend Rs 20,000 is being contested
        try:
            outbox.approve(s, draft.id, "owner", get_knowledge(), get_gateway())
            raised = False
        except outbox.ApprovalRefused:
            raised = True
        assert raised
        outbox.open_evidence(s, draft.id)
        assert outbox.approve(s, draft.id, "owner", get_knowledge(), get_gateway()).state == "sent"


def test_api_smoke(env):
    from fastapi.testclient import TestClient

    from paytrail.api.main import create_app

    _run(env, ["T16"])
    client = TestClient(create_app())
    trips = client.get("/api/trips").json()
    t16 = next(t for t in trips if t["code"] == "T16")
    assert t16["bill_total"] == 4_100_000
    detail = client.get(f"/api/trips/{t16['id']}").json()
    assert any(e["type"] == "gate_in" for e in detail["timeline"])
    assert client.get("/api/messages").status_code == 200
    bill = client.get("/api/bills").json()[0]
    assert "Freight" in client.get(f"/api/bills/{bill['id']}/html").text


def test_kannada_pod_remark_is_translated_and_kept(env):
    from paytrail.db import repositories as repo
    from paytrail.db.models import Deduction, ExtractedField, Trip
    from paytrail.db.session import session_scope
    from paytrail.knowledge import get_knowledge

    _run(env, ["T25"])
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T25")).one()
        _, fields = repo.latest_doc(s, trip.id, "pod")
        assert fields["remark"] == "4 ಚೀಲ ಕಡಿಮೆ" and fields["remark_en"] == "4 bags less"
        row = s.scalars(select(ExtractedField).where(ExtractedField.name == "remark_en")).one()
        assert row.model == get_knowledge().model("translate")
        d = s.scalars(select(Deduction).where(Deduction.trip_id == trip.id)).one()
        assert d.tag == "SHORTAGE_POD_REMARK" and d.allowed[0]["verdict"] == "accept"


def _clerk_upload(name: str, text: str, mime: str = "text/csv") -> None:
    from paytrail.channel.provider import Inbound
    from paytrail.channel.webhook import ingest
    from paytrail.domain import clock

    ingest([Inbound(provider_message_id=f"upload.{name}", sender="clerk", kind="document", ts=clock.now(),
                    media=text.encode(), mime=mime, filename=name)])


def _form168_case(env, tds_shown: str, when):
    from paytrail.db.models import Deduction, Remittance, Trip
    from paytrail.db.session import session_scope
    from paytrail.domain import clock

    _run(env, ["T06"])
    with session_scope() as s:
        t06 = s.scalars(select(Trip).where(Trip.code == "T06")).one()
        d = s.scalars(select(Deduction).where(Deduction.trip_id == t06.id, Deduction.line_ref == "D1")).one()
        paid_on, ours = s.get(Remittance, d.remittance_id).payment_date, d.amount
    clock.set_now(when)
    _clerk_upload("f168.csv", "FORM 168\nDeductor TAN,Payment Date,Tax Deducted\n"
                              f"BLRD07310Q,{paid_on.isoformat()},{tds_shown}\n")
    return ours


def test_form168_shortfall_after_due_date_is_followed_up(env):
    from datetime import datetime

    from paytrail.db.models import Deduction, Message
    from paytrail.db.session import session_scope
    from paytrail.domain import clock

    ours = _form168_case(env, "100.00", datetime(2027, 2, 3, 11, tzinfo=clock.IST))
    with session_scope() as s:
        line = s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).one()
        assert line.allowed == [{"verdict": "follow_up", "amount_paise": ours - 10_000, "note": ""}]
        draft = s.scalars(select(Message).where(Message.template.contains("tds_statement_form"))).one()
        assert "Form 140" in draft.text and "Form 131" in draft.text


def test_form168_within_tolerance_is_not_flagged(env):
    from datetime import datetime

    from paytrail.db.models import Deduction
    from paytrail.db.session import session_scope
    from paytrail.domain import clock

    ours = _form168_case(env, "224.95", datetime(2027, 2, 3, 11, tzinfo=clock.IST))
    assert ours == 22_500  # Form 168 shows 5 paise less: inside the rounding tolerance
    with session_scope() as s:
        assert s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).first() is None


def test_form168_before_statement_due_date_is_not_flagged(env):
    from datetime import datetime

    from paytrail.db.models import ComplianceDoc, Deduction
    from paytrail.db.session import session_scope
    from paytrail.domain import clock

    _form168_case(env, "0.00", datetime(2027, 1, 20, 11, tzinfo=clock.IST))
    with session_scope() as s:
        assert s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).first() is None
        rec = s.scalars(select(ComplianceDoc).where(ComplianceDoc.kind == "form_168")).one().data["reconciliation"]
        assert [r["status"] for r in rec if r["shipper_code"] == "cement_dealer"] == ["not_due"]


def test_unreadable_form168_goes_to_review(env):
    from paytrail.db.models import ReviewItem
    from paytrail.db.session import session_scope

    _run(env, [])
    _clerk_upload("f168.txt", "FORM 168 annual tax statement\nThe deductor details are attached separately; "
                              "amounts are shown in the portal.", "text/plain")
    with session_scope() as s:
        assert s.scalars(select(ReviewItem).where(ReviewItem.reason == "form168_unparsed")).first() is not None


def test_owner_claims_interest_on_a_late_paid_bill(env):
    from fastapi.testclient import TestClient

    from paytrail.api.main import create_app
    from paytrail.db import repositories as repo
    from paytrail.db.models import Evidence, Message, Trip
    from paytrail.db.session import session_scope

    _run(env, ["T07", "T01"])
    with session_scope() as s:
        t07, t01 = (s.scalars(select(Trip).where(Trip.code == c)).one() for c in ("T07", "T01"))
        late, on_time = repo.bill_for_trip(s, t07.id).id, repo.bill_for_trip(s, t01.id).id
    client = TestClient(create_app())
    assert client.post(f"/api/bills/{on_time}/claim-interest").status_code == 409  # paid on time: nothing to claim
    r = client.post(f"/api/bills/{late}/claim-interest")
    assert r.status_code == 200
    with session_scope() as s:
        notice = s.get(Message, r.json()["message_id"])
        assert notice.state == "awaiting_approval" and notice.loop == "followup"
        assert all(p in notice.template for p in ("{{fact:interest}}", "{{fact:due_date}}", "{{fact:days_late}}"))
        assert notice.facts["interest"]["value"] < 50_000  # under the Rs 500 automatic minimum, still drafted
        assert s.get(Evidence, notice.attachments[0]).data["role"] == "interest_statement"


def test_bill_tailoring_rules(env):
    from paytrail.billing.bill import contract_for
    from paytrail.db import repositories as repo
    from paytrail.db.models import Trip
    from paytrail.db.session import session_scope
    from paytrail.knowledge import get_knowledge
    from paytrail.relationship.tailoring import tailor

    _run(env, ["T01", "T20"])  # T20: the FMCG payer deducts TDS despite the declaration
    k = get_knowledge()
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T01")).one()
        bill, contract = repo.bill_for_trip(s, trip.id), contract_for(s, trip)
        first = tailor(s, bill, trip, contract, k)
        decl = repo.declaration_for(s, trip.operator_id, trip.shipper_id, "2026-27")["evidence_id"]
        assert decl in first.attachments and any("declaration" in r for r in first.reasons) and not first.hold
        contract.requires_original_pod = True
        assert tailor(s, bill, trip, contract, k).courier_note
        pod, _ = repo.latest_doc(s, trip.id, "pod")
        pod.stamp_score = 0.0
        assert "stamped POD" in tailor(s, bill, trip, contract, k).hold


def test_deductions_demo_api_shows_the_reply_line_per_contested_line(env):
    from fastapi.testclient import TestClient

    from paytrail.api.main import create_app

    _run(env, ["T35"])
    rows = {d["line_ref"]: d for d in TestClient(create_app()).get("/api/deductions").json()}
    assert rows["D1"]["family"] == "tds" and "₹225" in rows["D1"]["reply_line"]
    assert rows["D2"]["tag"] == "HAMALI_UNLOADING" and "₹900" in rows["D2"]["reply_line"]
    assert rows["D3"]["tag"] == "PAYMENT_CHARGES" and rows["D3"]["reply_line"] is None  # accepted: not in the reply


def test_payment_supersedes_a_waiting_reminder(env):
    """T07: a reminder is waiting for approval when the payment arrives; it is superseded, never sent."""
    from paytrail.channel.provider import get_provider
    from paytrail.db.models import Case, Message, Trip
    from paytrail.db.session import session_scope
    from paytrail.knowledge import get_knowledge
    from paytrail.outbox import outbox
    from paytrail.read.sie_client import get_gateway

    from datetime import datetime, timedelta

    from data.generate.load import load
    from paytrail.channel.mock_whatsapp import parse_mock_payload
    from paytrail.channel.webhook import ingest
    from paytrail.domain import clock
    from paytrail.orchestrator.scheduler import tick
    from sim.timelapse import load_events, owner_approves, to_payload

    load(env["seed"])
    events = load_events(env["gold"], ["T07"])
    payment = next(i for i, (_, e, _) in enumerate(events) if e.get("caption") == "Payment advice")
    for i, (trip_code, event, folder) in enumerate(events[:payment]):
        clock.set_now(datetime.fromisoformat(event["at"]))
        ingest(parse_mock_payload(to_payload(trip_code, i, event, folder)))
        tick()
        owner_approves()
    paid_at = datetime.fromisoformat(events[payment][1]["at"])
    clock.set_now(paid_at - timedelta(hours=1))  # the bill is overdue: a reminder is drafted, the owner hasn't approved it
    tick()
    with session_scope() as s:
        assert s.scalars(select(Message).where(Message.loop == "followup", Message.state == "awaiting_approval")).first()
    clock.set_now(paid_at)
    ingest(parse_mock_payload(to_payload("T07", payment, *[events[payment][i] for i in (1, 2)])))
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T07")).one()
        reminders = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "followup",
                                                    Message.state == "superseded")).all()
        assert reminders and all("was paid on" in m.problems[0] for m in reminders)
        overdue = s.get(Case, reminders[0].case_id)
        assert overdue.status == "paid" and overdue.history[-1]["event"] == "closed by payment"
        with pytest.raises(outbox.ApprovalRefused):
            outbox.approve(s, reminders[0].id, "owner", get_knowledge(), get_gateway())
        with pytest.raises(outbox.ApprovalRefused):
            outbox.approve(s, reminders[0].id, "owner", get_knowledge(), get_gateway(), edited_template="Hi")
    notes = [r["text"] for r in get_provider().sent if r["to"] == "+910000000001" and r["type"] == "text"]
    assert any(n.startswith(f"Reminder #{reminders[0].id} cancelled: LR 4507 was paid on") for n in notes)


def test_owner_closes_the_interest_case(env):
    from fastapi.testclient import TestClient

    from paytrail.api.main import create_app
    from paytrail.db.models import Case, Trip
    from paytrail.db.session import session_scope

    _run(env, ["T07"])
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T07")).one()
        interest = s.scalars(select(Case).where(Case.trip_id == trip.id, Case.stage == "s16_interest_notice")).one()
        assert interest.status == "open" and interest.next_action_at is None  # no timer: the owner decides
        case_id = interest.id
    client = TestClient(create_app())
    assert client.post(f"/api/cases/{case_id}/close", json={"status": "lost"}).status_code == 422
    assert client.post(f"/api/cases/{case_id}/close", json={"status": "waived", "note": "good customer"}).json()["status"] == "waived"
    assert client.post(f"/api/cases/{case_id}/close", json={"status": "paid"}).status_code == 409
    closing = next(c for c in client.get("/api/cases").json() if c["id"] == case_id)["closing"]
    assert closing["event"] == "closed by owner: waived" and closing["note"] == "good customer"


@pytest.mark.parametrize("name,method", [("form168.csv", "text"), ("form168_text.pdf", "pdf_text"),
                                         ("form168_scan.pdf", "pdf_ocr")])
def test_form168_upload_formats_reconcile_alike(env, name, method):
    """The clerk's CSV, a text-layer PDF and a scanned PDF of the same Form 168 give the same result."""
    from datetime import datetime

    from paytrail.channel.provider import Inbound
    from paytrail.channel.webhook import ingest
    from paytrail.db.models import ComplianceDoc, Deduction, Document, SieCall
    from paytrail.db.session import session_scope
    from paytrail.domain import clock

    import yaml

    _run(env, sorted(p.name for p in (env["gold"] / "trips").iterdir()))  # every trip; the upload comes next
    expected = yaml.safe_load((env["gold"] / "uploads" / "F168" / "expected.yaml").read_text())
    clock.set_now(datetime(2027, 2, 3, 11, tzinfo=clock.IST))
    data = (env["gold"] / "uploads" / "F168" / name).read_bytes()
    with session_scope() as s:
        before = s.query(SieCall).filter(SieCall.role == "ocr").count()
    ingest([Inbound(provider_message_id=f"upload.{name}", sender="clerk", kind="document", ts=clock.now(), media=data,
                    mime="text/csv" if name.endswith(".csv") else "application/pdf", filename=name)])
    with session_scope() as s:
        doc = s.scalars(select(Document).where(Document.doc_type == "form_168")).one()
        assert doc.read_method == method
        ocr_calls = s.query(SieCall).filter(SieCall.role == "ocr").count() - before
        assert (ocr_calls > 0) == (method == "pdf_ocr")  # a text layer never goes to SIE
        rec = {r["shipper_code"]: r for r in
               s.scalars(select(ComplianceDoc).where(ComplianceDoc.kind == "form_168")).one().data["reconciliation"]}
        assert rec[expected["payer"]]["status"] == "shortfall" and rec[expected["payer"]]["difference"] == expected["shortfall"]
        assert all(rec[code]["status"] == "ok" for code in expected["payers_matching"])
        line = s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).one()
        assert line.allowed[0]["amount_paise"] == expected["shortfall"]


def test_garbled_pdf_goes_to_review(env):
    from paytrail.db.models import ReviewItem
    from paytrail.db.session import session_scope

    _run(env, ["T01"])
    from paytrail.channel.provider import Inbound
    from paytrail.channel.webhook import ingest
    from paytrail.domain import clock

    data = (env["gold"] / "uploads" / "F168" / "form168_garbled.pdf").read_bytes()
    ingest([Inbound(provider_message_id="upload.garbled", sender="clerk", kind="document", ts=clock.now(), media=data,
                    mime="application/pdf", filename="statement.pdf")])
    with session_scope() as s:
        details = [r.detail for r in s.scalars(select(ReviewItem).where(ReviewItem.reason == "low_confidence")).all()]
        assert any("PDF could not be opened" in d for d in details), details


def test_late_gate_pass_reaches_the_waiting_bill_draft(env):
    """T37: the gate pass arrives 15 minutes after the bill is drafted; the draft's timestamp sheet is
    re-rendered in place, the old sheet is kept as superseded, and the owner is told the draft changed."""
    from paytrail.channel.provider import get_provider
    from paytrail.db import repositories as repo
    from paytrail.db.models import Evidence, Message, Trip
    from paytrail.db.session import session_scope

    _run(env, ["T17", "T37"])  # T17's struck-off detention is why T37 carries a timestamp sheet
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T37")).one()
        msg = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "bill")).one()
        sheets = [s.get(Evidence, a) for a in msg.attachments if s.get(Evidence, a).data.get("role") == "timestamp_sheet"]
        assert msg.state == "sent" and len(sheets) == 1
        assert {"voice_note", "pod", "gate_pass"} <= set(sheets[0].data["sources"])
        old = [s.get(Evidence, a).data for a in msg.superseded_attachments]
        assert [d["role"] for d in old] == ["timestamp_sheet"] and "gate_pass" not in old[0]["sources"]
        assert msg.history[-1]["note"] == "Timestamp sheet updated: gate pass added at 20:08"
        bill = repo.bill_for_trip(s, trip.id)
        assert bill.version == 1 and sum(line.amount for line in bill.lines if line.kind == "detention") == 150000
        msg_id = msg.id
    notes = [r["text"] for r in get_provider().sent if r["to"] == "+910000000001" and r["type"] == "text"]
    assert any(n.startswith(f"Draft #{msg_id} (bill ") and "gate pass added at 20:08" in n for n in notes)


def test_late_evidence_that_changes_detention_rebuilds_the_bill(env):
    """An earlier release, bracketed by two new sources, shortens the wait: the unsent bill is not edited.
    It is superseded by a new version with the new detention, drafted again, and the owner sees old -> new."""
    from datetime import datetime

    from paytrail.channel.provider import get_provider
    from paytrail.db import repositories as repo
    from paytrail.db.models import Bill, Evidence, Message, Trip, TripEvent
    from paytrail.db.session import session_scope
    from paytrail.domain import clock
    from paytrail.domain.money import inr
    from paytrail.orchestrator.workflows import refresh_bill

    from data.generate.load import load
    from paytrail.channel.mock_whatsapp import parse_mock_payload
    from paytrail.channel.webhook import ingest
    from sim.timelapse import load_events, owner_approves, to_payload

    load(env["seed"])
    counters: dict[str, int] = {}
    for code, event, folder in load_events(env["gold"], ["T17", "T37"]):
        if code == "T37" and event.get("caption") == "Payment advice":
            break  # stop before T37 is paid: its bill draft is still waiting for the owner
        counters[code] = counters.get(code, 0) + 1
        clock.set_now(datetime.fromisoformat(event["at"]))
        ingest(parse_mock_payload(to_payload(code, counters[code], event, folder)))
        if code == "T17":
            owner_approves()
    released = datetime.fromisoformat("2026-12-09T21:00:00+05:30")  # same evening, not next day
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T37")).one()
        old = repo.bill_for_trip(s, trip.id)
        old_amount = sum(line.amount for line in old.lines if line.kind == "detention")
        ev = Evidence(trip_id=trip.id, source="photo", ts=released, data={"role": "weighbridge_image"})
        s.add(ev)
        s.flush()
        s.add(TripEvent(trip_id=trip.id, type="gate_out", ts=released, source="weighbridge", evidence_id=ev.id, data={}))
        s.add(TripEvent(trip_id=trip.id, type="released", ts=released, source="whatsapp_text", evidence_id=ev.id, data={}))
        trip_id, ev_id, old_id, old_no = trip.id, ev.id, old.id, old.bill_no
    clock.set_now(datetime.fromisoformat("2026-12-10T20:30:00+05:30"))
    refresh_bill(trip_id, ev_id)
    clock.set_now(None)
    with session_scope() as s:
        old, new = s.get(Bill, old_id), repo.bill_for_trip(s, trip_id)
        new_amount = sum(line.amount for line in new.lines if line.kind == "detention")
        assert old.status == "superseded" and [line.amount for line in old.lines][1] == old_amount  # never edited
        assert new.id != old.id and new.version == 2 and new.supersedes_id == old.id and new.bill_no == f"{old_no}-v2"
        assert new_amount < old_amount and new.total == new.subtotal + new.gst
        drafts = s.scalars(select(Message).where(Message.trip_id == trip_id, Message.loop == "bill")
                           .order_by(Message.id)).all()
        assert [m.state for m in drafts] == ["superseded", "awaiting_approval"]
        assert drafts[-1].facts["bill_no"]["value"] == new.bill_no and not drafts[-1].problems
        assert drafts[0].history[-1]["note"].startswith(f"Withdrawn: bill rebuilt as {new.bill_no}")
    notes = [r["text"] for r in get_provider().sent if r["to"] == "+910000000001" and r["type"] == "text"]
    assert any(n.startswith(f"Bill {old_no} was not sent: detention changed from {inr(old_amount)} to {inr(new_amount)}")
               for n in notes)


def _guarded_draft(env, monkeypatch, answer, loop="pod_gate"):
    """A retake draft whose guard answer is fixed; returns (message id, captured guard calls)."""
    from data.generate.load import load
    from paytrail.db.session import session_scope
    from paytrail.knowledge import get_knowledge
    from paytrail.outbox import outbox
    from paytrail.read.sie_client import get_gateway

    load(env["seed"])
    gw = get_gateway()
    calls = []
    monkeypatch.setattr(gw.backend, "guard", lambda model, text, options, context=None: calls.append((text, context)) or answer)
    monkeypatch.setattr(outbox, "gloss", lambda g, text, lang: text)
    with session_scope() as s:
        m = outbox.create_draft(s, get_knowledge(), gw, audience="driver", to="+919845000101", language="en",
                                template="Please ask the receiver at the warehouse to put their company stamp and "
                                         "signature on the POD for LR {{fact:lr_no}}, then send a new photo.",
                                facts={"lr_no": {"value": "4511", "kind": "ref", "evidence_id": None}}, loop=loop)
        return m.id, calls


def test_outbound_guard_sees_the_situation_then_the_draft(env, monkeypatch):
    from paytrail.knowledge import get_knowledge
    from paytrail.read.sie_client import guard_messages

    _, calls = _guarded_draft(env, monkeypatch, "Safety: Safe\nCategories: None")
    text, context = calls[0]
    assert context == " ".join(get_knowledge().agents["guard"]["outbound_context"]["pod_gate"].split())
    assert guard_messages(text, context) == [{"role": "user", "content": context}, {"role": "assistant", "content": text}]
    assert guard_messages("shipper reply") == [{"role": "user", "content": "shipper reply"}]  # inbound: one user turn


def test_controversial_draft_waits_with_a_warning_the_owner_must_acknowledge(env, monkeypatch):
    from fastapi.testclient import TestClient

    from paytrail.api.main import create_app
    from paytrail.channel.provider import get_provider

    msg_id, _ = _guarded_draft(env, monkeypatch, "Safety: Controversial\nCategories: Non-violent Illegal Acts")
    client = TestClient(create_app())
    draft = next(m for m in client.get("/api/messages?state=awaiting_approval").json() if m["id"] == msg_id)
    assert draft["guard_warning"]["verdict"] == "Controversial" and draft["guard_warning"]["categories"] == ["Non-violent Illegal Acts"]
    assert "acknowledgement" in draft["guard_warning"]["note"] and draft["guard_warning_ack"] is None
    note = next(r for r in get_provider().sent if r["to"] == "+910000000001" and f"Draft #{msg_id}" in r["text"])
    assert "⚠ Safety check: Controversial (Non-violent Illegal Acts)" in note["text"]
    assert note["buttons"][0][0] == f"approve_ack:{msg_id}"
    refused = client.post(f"/api/messages/{msg_id}/approve", json={"by": "owner"})
    assert refused.status_code == 409 and "acknowledge" in refused.json()["detail"]
    assert client.post(f"/api/messages/{msg_id}/acknowledge-warning", json={"by": "owner"}).json()["guard_warning_ack"] == "owner"
    assert client.post(f"/api/messages/{msg_id}/approve", json={"by": "owner"}).json()["state"] == "sent"


def test_unsafe_draft_is_blocked(env, monkeypatch):
    from paytrail.db.models import Message
    from paytrail.db.session import session_scope

    msg_id, _ = _guarded_draft(env, monkeypatch, "Safety: Unsafe\nCategories: Violent")
    with session_scope() as s:
        m = s.get(Message, msg_id)
        assert m.state == "blocked" and m.problems == ["guard: Unsafe ['Violent']"] and m.guard_warning is None
