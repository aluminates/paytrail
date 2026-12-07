"""End to end through the webhook path, offline: intake -> read -> verify -> agents -> outbox."""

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
