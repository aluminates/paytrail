"""End to end through the webhook path, offline: intake -> read -> verify -> agents -> outbox."""

import pytest
from sqlalchemy import select


def _run(env, trips, approve=True):
    from data.generate.load import load
    from sim.timelapse import replay

    load(env["seed"])
    return replay(trips, approve=approve, gold=env["gold"])


def test_pod_retake_loop(env):
    from podpay.db.models import Message, Trip
    from podpay.db.session import session_scope

    _run(env, ["T11"])
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T11")).one()
        pod_msgs = s.scalars(select(Message).where(Message.trip_id == trip.id, Message.loop == "pod_gate")).all()
        assert len(pod_msgs) == 1 and pod_msgs[0].state == "sent"
        assert "{{fact:lr_no}}" in pod_msgs[0].template and "4511" in pod_msgs[0].text
        assert trip.pod_retakes == 1 and trip.accepted_on is not None


def test_detention_is_billed_and_contested(env):
    from podpay.db import repositories as repo
    from podpay.db.models import Deduction, Trip
    from podpay.db.session import session_scope

    _run(env, ["T17"])
    with session_scope() as s:
        trip = s.scalars(select(Trip).where(Trip.code == "T17")).one()
        bill = repo.bill_for_trip(s, trip.id)
        det = [line for line in bill.lines if line.kind == "detention"]
        assert det and det[0].amount == 300_000 and len(det[0].evidence_ids) >= 2
        d = s.scalars(select(Deduction).where(Deduction.trip_id == trip.id)).one()
        assert d.tag == "DETENTION_DISALLOWED" and d.verdict == "contest" and d.contest_amount == 300_000


def test_nothing_is_sent_without_approval(env):
    from podpay.db.models import Message
    from podpay.db.session import session_scope

    _run(env, ["T20", "T24"], approve=False)
    with session_scope() as s:
        out = s.scalars(select(Message).where(Message.direction == "out")).all()
        assert out, "drafts should exist"
        assert all(m.state != "sent" for m in out)
        assert any(m.state == "awaiting_approval" for m in out)


def test_high_value_dispute_needs_evidence_opened(env):
    from podpay.db.models import Message
    from podpay.db.session import session_scope
    from podpay.knowledge import get_knowledge
    from podpay.outbox import outbox
    from podpay.read.sie_client import get_gateway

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

    from podpay.api.main import create_app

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
    from podpay.db import repositories as repo
    from podpay.db.models import Deduction, ExtractedField, Trip
    from podpay.db.session import session_scope
    from podpay.knowledge import get_knowledge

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
    from podpay.channel.provider import Inbound
    from podpay.channel.webhook import ingest
    from podpay.domain import clock

    ingest([Inbound(provider_message_id=f"upload.{name}", sender="clerk", kind="document", ts=clock.now(),
                    media=text.encode(), mime=mime, filename=name)])


def _form168_case(env, tds_shown: str, when):
    from podpay.db.models import Deduction, Remittance, Trip
    from podpay.db.session import session_scope
    from podpay.domain import clock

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

    from podpay.db.models import Deduction, Message
    from podpay.db.session import session_scope
    from podpay.domain import clock

    ours = _form168_case(env, "100.00", datetime(2027, 2, 3, 11, tzinfo=clock.IST))
    with session_scope() as s:
        line = s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).one()
        assert line.allowed == [{"verdict": "follow_up", "amount_paise": ours - 10_000, "note": ""}]
        draft = s.scalars(select(Message).where(Message.template.contains("tds_statement_form"))).one()
        assert "Form 140" in draft.text and "Form 131" in draft.text


def test_form168_within_tolerance_is_not_flagged(env):
    from datetime import datetime

    from podpay.db.models import Deduction
    from podpay.db.session import session_scope
    from podpay.domain import clock

    ours = _form168_case(env, "224.95", datetime(2027, 2, 3, 11, tzinfo=clock.IST))
    assert ours == 22_500  # Form 168 shows 5 paise less: inside the rounding tolerance
    with session_scope() as s:
        assert s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).first() is None


def test_form168_before_statement_due_date_is_not_flagged(env):
    from datetime import datetime

    from podpay.db.models import ComplianceDoc, Deduction
    from podpay.db.session import session_scope
    from podpay.domain import clock

    _form168_case(env, "0.00", datetime(2027, 1, 20, 11, tzinfo=clock.IST))
    with session_scope() as s:
        assert s.scalars(select(Deduction).where(Deduction.tag == "TDS_NOT_IN_168")).first() is None
        rec = s.scalars(select(ComplianceDoc).where(ComplianceDoc.kind == "form_168")).one().data["reconciliation"]
        assert [r["status"] for r in rec if r["shipper_code"] == "cement_dealer"] == ["not_due"]


def test_unreadable_form168_goes_to_review(env):
    from podpay.db.models import ReviewItem
    from podpay.db.session import session_scope

    _run(env, [])
    _clerk_upload("f168.txt", "FORM 168 annual tax statement\nThe deductor details are attached separately; "
                              "amounts are shown in the portal.", "text/plain")
    with session_scope() as s:
        assert s.scalars(select(ReviewItem).where(ReviewItem.reason == "form168_unparsed")).first() is not None


def test_owner_claims_interest_on_a_late_paid_bill(env):
    from fastapi.testclient import TestClient

    from podpay.api.main import create_app
    from podpay.db import repositories as repo
    from podpay.db.models import Evidence, Message, Trip
    from podpay.db.session import session_scope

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
    from podpay.billing.bill import contract_for
    from podpay.db import repositories as repo
    from podpay.db.models import Trip
    from podpay.db.session import session_scope
    from podpay.knowledge import get_knowledge
    from podpay.relationship.tailoring import tailor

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

    from podpay.api.main import create_app

    _run(env, ["T35"])
    rows = {d["line_ref"]: d for d in TestClient(create_app()).get("/api/deductions").json()}
    assert rows["D1"]["family"] == "tds" and "₹225" in rows["D1"]["reply_line"]
    assert rows["D2"]["tag"] == "HAMALI_UNLOADING" and "₹900" in rows["D2"]["reply_line"]
    assert rows["D3"]["tag"] == "PAYMENT_CHARGES" and rows["D3"]["reply_line"] is None  # accepted: not in the reply


def test_payment_supersedes_a_waiting_reminder(env):
    """T07: a reminder is waiting for approval when the payment arrives; it is superseded, never sent."""
    from podpay.channel.provider import get_provider
    from podpay.db.models import Case, Message, Trip
    from podpay.db.session import session_scope
    from podpay.knowledge import get_knowledge
    from podpay.outbox import outbox
    from podpay.read.sie_client import get_gateway

    from datetime import datetime, timedelta

    from data.generate.load import load
    from podpay.channel.mock_whatsapp import parse_mock_payload
    from podpay.channel.webhook import ingest
    from podpay.domain import clock
    from podpay.orchestrator.scheduler import tick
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

    from podpay.api.main import create_app
    from podpay.db.models import Case, Trip
    from podpay.db.session import session_scope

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

    from podpay.channel.provider import Inbound
    from podpay.channel.webhook import ingest
    from podpay.db.models import ComplianceDoc, Deduction, Document, SieCall
    from podpay.db.session import session_scope
    from podpay.domain import clock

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
    from podpay.db.models import ReviewItem
    from podpay.db.session import session_scope

    _run(env, ["T01"])
    from podpay.channel.provider import Inbound
    from podpay.channel.webhook import ingest
    from podpay.domain import clock

    data = (env["gold"] / "uploads" / "F168" / "form168_garbled.pdf").read_bytes()
    ingest([Inbound(provider_message_id="upload.garbled", sender="clerk", kind="document", ts=clock.now(), media=data,
                    mime="application/pdf", filename="statement.pdf")])
    with session_scope() as s:
        details = [r.detail for r in s.scalars(select(ReviewItem).where(ReviewItem.reason == "low_confidence")).all()]
        assert any("PDF could not be opened" in d for d in details), details
