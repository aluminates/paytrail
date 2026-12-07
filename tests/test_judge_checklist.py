"""The eight things a judge checks, one test each, in mock mode (no keys). `make verify` runs this module
and prints the table it writes to runs/judge_checklist.md. VERIFY.md says where to see each one."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from paytrail.settings import ROOT

CHECKS = [
    ("1", "Ingestion of POD, LR, invoice and e-way bill (submit your own or a sample)",
     "Trips: four document chips per trip; Submit a document"),
    ("2", "Extraction with source references", "Trip detail: Fields read, each with its source photo"),
    ("3", "Validation: missing stamp, LR mismatch, unreadable photo, wrong TDS", "Overview cards; trip T11, T14, T29, T20"),
    ("4", "Retake loop (T11)", "Approvals: approve the retake; Submit a document: stamped POD sample; bill follows"),
    ("5", "Billing packet with evidence (T16, T37)", "Trip detail: Bill generated; Billing: attachments with reasons"),
    ("6", "Remittance: multi-line payment, one reply (T35)", "Recovery; Approvals: T35's reply"),
    ("7", "Agent safety: no send tool, approval gates, no typed numbers", "Approvals: 'sent only after your approval'"),
    ("8", "Runs in minutes with no keys", "make demo · docker compose up"),
]
RESULTS: dict[str, str] = {}


@pytest.fixture(scope="module", autouse=True)
def table():
    yield
    out = ROOT / "runs" / "judge_checklist.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = ["| # | Check | How it's shown | Result |", "| --- | --- | --- | --- |"]
    rows += [f"| {n} | {what} | {how} | {RESULTS.get(n, 'FAIL')} |" for n, what, how in CHECKS]
    out.write_text("\n".join(rows) + "\n", encoding="utf-8")


def passed(n: str) -> None:
    RESULTS[n] = "PASS"


def _replay(env, trips, hold=None):
    from data.generate.load import load
    from sim.timelapse import replay

    load(env["seed"])
    replay(trips, gold=env["gold"], hold=hold)


def _client():
    from fastapi.testclient import TestClient

    from paytrail.api.main import create_app

    return TestClient(create_app())


def _trip(s, code):
    from paytrail.db.models import Trip

    return s.scalars(select(Trip).where(Trip.code == code)).one()


def test_1_ingestion_of_four_documents_and_submit(env):
    _replay(env, ["T16"])
    c = _client()
    trips = {t["trip"]: t for t in c.get("/api/trip-list").json()}
    assert set(trips["T16"]["documents"]) >= {"lr_image", "ewb_image", "invoice_image", "pod_image"}
    t16 = trips["T16"]["id"]
    samples = c.get(f"/api/trips/{t16}/samples").json()
    invoice = next(x for x in samples if x["doc_type"] == "invoice")
    sent = c.post(f"/api/trips/{t16}/submit", data={"doc_type": "invoice", "sample": invoice["name"]}).json()
    assert sent["read_as"] == "invoice"
    own = c.post(f"/api/trips/{t16}/submit", data={"doc_type": "pod"},
                 files={"file": ("mine.jpg", b"\xff\xd8\xff\xe0 my own photo", "image/jpeg")}).json()
    assert own["note"].startswith("Demo mode reads the sample documents.") and own["read_as"] == "unknown"
    story = c.get(f"/api/trips/{t16}/story").json()
    assert any(r["reason"] == "low_confidence" and r["status"] == "open" for r in story["reviews"])
    assert story["trip"]["stage"] != "Needs review"  # a stray photo doesn't reopen a billed trip
    passed("1")


def test_2_every_field_links_to_its_source_photo(env):
    _replay(env, ["T16"])
    c = _client()
    t16 = next(t for t in c.get("/api/trip-list").json() if t["trip"] == "T16")["id"]
    fields = c.get(f"/api/trips/{t16}").json()["fields"]
    assert {f["doc_type"] for f in fields} >= {"lr", "eway_bill", "invoice", "pod"}
    assert all(f["document_id"] and f["media_url"] for f in fields)
    assert c.get(fields[0]["media_url"]).status_code == 200
    passed("2")


def test_3_validation_catches_the_four_faults(env):
    from paytrail.db.models import Deduction, Message, ReviewItem
    from paytrail.db.session import session_scope

    _replay(env, ["T11", "T14", "T29", "T20"])
    with session_scope() as s:
        t11, t14, t29, t20 = (_trip(s, c) for c in ("T11", "T14", "T29", "T20"))
        assert s.scalars(select(Message).where(Message.trip_id == t11.id, Message.loop == "pod_gate")).first()
        reasons = {(r.trip_id, r.reason) for r in s.scalars(select(ReviewItem))}
        assert (t14.id, "lr_mismatch") in reasons and (t29.id, "low_confidence") in reasons
        d = s.scalars(select(Deduction).where(Deduction.trip_id == t20.id)).one()
        assert (d.tag, d.verdict, d.contest_amount) == ("TDS_EXEMPT_DECLARED", "contest", d.amount)
    passed("3")


def test_4_retake_loop(env):
    from paytrail.db.models import Bill, Message
    from paytrail.db.session import session_scope

    _replay(env, ["T11"], hold=["T11"])
    c = _client()
    with session_scope() as s:
        t11 = _trip(s, "T11")
        draft = s.scalars(select(Message).where(Message.trip_id == t11.id, Message.loop == "pod_gate")).one()
        assert draft.state == "awaiting_approval" and s.scalars(select(Bill).where(Bill.trip_id == t11.id)).first() is None
        trip_id, draft_id = t11.id, draft.id
    assert c.post(f"/api/messages/{draft_id}/approve", json={"by": "owner"}).json()["state"] == "sent"
    sent = c.post(f"/api/trips/{trip_id}/submit", data={"doc_type": "pod", "sample": "pod_2_retake.jpg"}).json()
    assert sent["read_as"] == "pod"
    steps = {s["key"]: s for s in c.get(f"/api/trips/{trip_id}/story").json()["steps"]}
    assert steps["retake"]["title"].endswith("retake passed") and "bill" in steps
    passed("4")


def test_5_billing_packet_with_evidence(env):
    _replay(env, ["T16", "T17", "T37"])
    c = _client()
    trips = {t["trip"]: t["id"] for t in c.get("/api/trip-list").json()}
    bill16 = {s["key"]: s for s in c.get(f"/api/trips/{trips['T16']}/story").json()["steps"]}["bill"]["bill"]
    detention = next(line for line in bill16["lines"] if line["description"].startswith("Detention"))
    assert detention["amount"] == 300_000 and len(detention["evidence"]) >= 2
    bill37 = next(b for b in c.get("/api/bills").json() if b["trip"] == "T37")
    assert any(a["label"] == "Detention timestamp sheet" for a in bill37["attachments"]) and bill37["reasons"]
    passed("5")


def test_6_multi_line_remittance_gets_one_reply(env):
    from paytrail.db.models import Deduction, Message
    from paytrail.db.session import session_scope

    _replay(env, ["T35"])
    with session_scope() as s:
        t35 = _trip(s, "T35")
        verdicts = {d.line_ref: d.verdict for d in s.scalars(select(Deduction).where(Deduction.trip_id == t35.id))}
        assert verdicts == {"D1": "partial", "D2": "contest", "D3": "accept"}
        replies = s.scalars(select(Message).where(Message.trip_id == t35.id, Message.loop == "deduction")).all()
        assert len(replies) == 1
        named = sorted(set(re.findall(r"\{\{fact:(D\d)\.contest_amount\}\}", replies[0].template)))
        assert named == ["D1", "D2"]
    passed("6")


def test_7_agent_safety(env):
    from data.generate.load import load
    from paytrail.channel.provider import get_provider
    from paytrail.db.session import session_scope
    from paytrail.knowledge import get_knowledge
    from paytrail.outbox import outbox
    from paytrail.read.sie_client import get_gateway
    from paytrail.verify import draft_check

    tools = set()
    for path in (ROOT / "src" / "paytrail" / "agents").glob("*.py"):
        tools |= set(re.findall(r'Tool\(\s*"([a-z_]+)"', path.read_text(encoding="utf-8")))
    assert tools and not [t for t in tools if re.search(r"send|approve|whatsapp|outbox", t)]  # no send tool exists

    load(env["seed"])
    k, gw = get_knowledge(), get_gateway()
    fact = {"a": {"value": 2_500_000, "kind": "money", "evidence_id": None}}
    assert draft_check.check("Please refund 25,000 now.", {}, k)  # a typed number blocks the draft
    with session_scope() as s:
        m = outbox.create_draft(s, k, gw, audience="shipper", to="+919900000201", language="en",
                                template="Please refund {{fact:a}}.", facts=fact, loop="deduction")
        assert m.state == "awaiting_approval"
        assert not [r for r in get_provider().sent if r["to"] == "+919900000201"]  # drafted, not sent
        with pytest.raises(outbox.ApprovalRefused, match="open the evidence"):
            outbox.approve(s, m.id, "owner", k, gw)  # high value: evidence first
        m.guard_warning = {"verdict": "Controversial", "categories": ["PII"], "note": "check"}
        outbox.open_evidence(s, m.id)
        with pytest.raises(outbox.ApprovalRefused, match="acknowledge"):
            outbox.approve(s, m.id, "owner", k, gw)  # warned: acknowledge first
        outbox.acknowledge_warning(s, m.id, "owner")
        assert outbox.approve(s, m.id, "owner", k, gw).state == "sent"
    app_js = (ROOT / "dashboard" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "Drafted by the agent · sent only after your approval" in app_js
    passed("7")


def test_8_judge_runs_it_with_no_keys(env):
    from paytrail.db.models import Message, Trip
    from paytrail.db.session import session_scope

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    box = readme[:readme.index("```\n", readme.index("```bash")) + 4]  # the first code box
    assert "Run it in 2 minutes" in box and "make demo" in box and "docker compose up" in box
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert re.search(r"^demo:", makefile, re.M) and "--hold T11 T16 T20 T35" in makefile and "SIE_MODE=mock" in makefile
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "required: false" in compose and "demo_start.py" in compose
    _replay(env, None, hold=["T11", "T16", "T20", "T35"])
    with session_scope() as s:
        waiting = s.scalars(select(Message).where(Message.state == "awaiting_approval")).all()
        assert sorted(s.get(Trip, m.trip_id).code for m in waiting) == ["T11", "T16", "T20", "T35"]
    passed("8")

