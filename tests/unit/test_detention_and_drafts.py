from datetime import datetime, timedelta

from podpay.domain.clock import IST
from podpay.verify import detention, draft_check
from podpay.verify.draft_check import fact

A = datetime(2026, 11, 1, 8, 0, tzinfo=IST)


def ev(kind, ts, source, eid=None):
    return {"type": kind, "ts": ts, "source": source, "evidence_id": eid}


def test_detention_needs_two_independent_sources():
    events = [ev("reached", A, "voice_note", 1), ev("gate_in", A + timedelta(minutes=15), "gate_pass", 2),
              ev("pod_signed", A + timedelta(hours=30), "pod", 3), ev("released", A + timedelta(hours=30, minutes=15), "voice_note", 4)]
    r = detention.compute(events, 4, {"per_day": 150_000, "rounding": "ceil_day"})
    assert r.claimable and r.days == 2 and r.amount == 300_000
    assert r.arrival == A + timedelta(minutes=15)  # conservative: the later arrival
    assert r.release == A + timedelta(hours=30)  # conservative: the earlier release


def test_fastag_never_brackets_the_wait():
    events = [ev("reached", A, "fastag"), ev("gate_in", A + timedelta(minutes=10), "gate_pass"),
              ev("released", A + timedelta(hours=30), "voice_note"), ev("gate_out", A + timedelta(hours=30, minutes=5), "gate_pass")]
    r = detention.compute(events, 4, {"per_day": 150_000})
    assert not r.claimable and r.arrival is None


def test_no_terms_is_goodwill_only_and_scale():
    events = [ev("reached", A, "voice_note"), ev("gate_in", A, "gate_pass"),
              ev("released", A + timedelta(hours=80), "voice_note"), ev("gate_out", A + timedelta(hours=80), "gate_pass")]
    assert detention.compute(events, 6, None).goodwill
    scale = {"scale": [{"from_day": 1, "to_day": 2, "per_day": 150_000}, {"from_day": 3, "per_day": 200_000}]}
    r = detention.compute(events, 12, scale)
    assert r.days == 3 and r.amount == 150_000 * 2 + 200_000


def test_draft_checker_blocks_numbers_in_any_script(k):
    facts = {"amount": fact(480_000, "money"), "lr_no": fact("4524", "ref")}
    assert draft_check.check("Please release {{fact:amount}} for LR {{fact:lr_no}}.", facts, k) == []
    assert draft_check.check("Please release Rs 4,800 now.", facts, k)
    assert draft_check.check("ದಯವಿಟ್ಟು ೪೮೦೦ ಕೊಡಿ", facts, k)  # Kannada digits
    assert draft_check.check("{{fact:interest}}", facts, k)  # unknown fact
    assert draft_check.render("Release {{fact:amount}}", facts, k) == "Release ₹4,800"


def test_draft_checker_rule_status(k):
    assert draft_check.check("{{rule:tds.exemption.transporter}}", {}, k) == []
    assert draft_check.check("{{rule:gst.gta.detention}}", {}, k)  # judgement: never in a draft
    assert draft_check.check("{{rule:contract.detention}}", {}, k)  # background without note
    assert draft_check.check("{{rule:contract.detention}} {{note:verify}}", {}, k) == []
    text = draft_check.render("{{rule:tds.exemption.transporter}}", {}, k)
    assert "393(4)" in text and "Income-tax Act, 2025" in text
