"""The recorded-demo path offline: --stage holds T11, T16, T35 before their moments; the driver plays them
through the webhook (mock SIE + mock LLM) and each step lands; the voice truth helper; pre-warm."""

from __future__ import annotations

import argparse
import hashlib
import json

from sqlalchemy import select


def test_stage_then_drive_every_step(env, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from data.generate.load import load
    from paytrail.api.main import create_app
    from paytrail.db.models import Deduction, Document, Evidence, Trip
    from paytrail.db.session import session_scope
    from sim import demo_driver
    from sim.timelapse import replay

    load(env["seed"])
    replay(gold=env["gold"], stage=True)
    with session_scope() as s:
        trip = {t.code: t.id for t in s.scalars(select(Trip)).all()}
        assert not s.scalars(select(Document).where(Document.trip_id == trip["T11"], Document.doc_type == "pod")).all()
        assert not s.scalars(select(Evidence).where(Evidence.trip_id == trip["T16"], Evidence.source == "voice_note")).all()
        assert not s.scalars(select(Deduction).where(Deduction.trip_id == trip["T35"])).all()
        assert s.scalars(select(Deduction).where(Deduction.trip_id == trip["T20"])).all()  # other trips replay fully

    monkeypatch.setenv("DEMO_CONTROLS", "true")
    from paytrail.settings import reset_settings_cache

    reset_settings_cache()
    monkeypatch.setattr(demo_driver, "GOLD", env["gold"])
    monkeypatch.setattr(demo_driver, "SEED", env["seed"])
    monkeypatch.setattr(demo_driver, "VOICE", tmp_path / "no_recordings")  # the trip's own (mock-readable) note
    args = argparse.Namespace(auto=True, pause=0, fallback_mock=False, wa=False, url="", timeout=60)
    d = demo_driver.Driver(args)
    d.http = TestClient(create_app())
    assert d.modes()["sie_mode"] == "mock"
    warm = d.http.post("/api/demo/prewarm").json()["calls"]
    assert [c["role"] for c in warm] == ["ocr", "detect", "speech", "translate", "extract", "decide", "guard"]
    assert all(c["ok"] for c in warm)
    for name in ("voice", "retake", "payment"):
        d.run(name, lambda name=name: demo_driver.STEPS[name](d))
    assert [n for n, _ in d.timings] == ["voice", "retake", "payment"]  # no step failed

    story = d.get(f"/trips/{trip['T16']}/story")
    voice = next(e for st in story["steps"] if st["key"] == "documents" for e in st["items"] if e["kind"] == "voice")
    assert voice["intent"] == "reached" and voice["transcript"] and voice["english"] and voice["mp3_url"]
    assert d.http.get(voice["media_url"]).headers["content-type"].startswith("audio/")
    assert {st["key"] for st in d.get(f"/trips/{trip['T11']}/story")["steps"]} >= {"retake", "bill"}
    assert len([x for x in d.get("/deductions") if x["trip"] == "T35"]) == 3


def test_voice_truth_maps_both_copies_of_a_recording(tmp_path):
    import importlib.util

    from paytrail.settings import ROOT

    spec = importlib.util.spec_from_file_location("voice_truth", ROOT / "scripts" / "voice_truth.py")
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    (tmp_path / "reached_hi.mp3").write_bytes(b"mp3 bytes")
    (tmp_path / "reached_wa_hi.ogg").write_bytes(b"ogg bytes")
    (tmp_path / "unscripted_kn.mp3").write_bytes(b"other")
    lines = tmp_path / "lines.yaml"
    lines.write_text("reached_hi: {language: hi, transcript: 'मैं पहुँच गया', transcript_en: 'I have reached'}\n",
                     encoding="utf-8")
    assert vt.build(tmp_path, lines) == {"files": 2, "no_line": ["unscripted_kn.mp3"]}
    truth = json.loads((tmp_path / "truth_index.json").read_text(encoding="utf-8"))
    assert truth[hashlib.sha256(b"ogg bytes").hexdigest()]["transcript_en"] == "I have reached"
