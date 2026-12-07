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
