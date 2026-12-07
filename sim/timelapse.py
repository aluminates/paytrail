"""Time-lapse simulator: replays the gold trips' WhatsApp messages on one shared clock, through
the same webhook path as production, with an owner persona that approves drafts.

  python -m sim.timelapse                    # all gold trips and uploads, mock SIE + mock LLM (from .env)
  python -m sim.timelapse --trips T16 T20    # a subset
  python -m sim.timelapse --no-approve       # leave every draft waiting (see the approval queue)

The owner persona approves every draft that passed the checks once it has waited --review-minutes
(default 30: the owner checks his phone, he does not sit on it), so evidence arriving in that window
still reaches the draft (e.g. T37's gate pass). For amounts above the review limit it first opens the
evidence, as the real owner must. Nothing is sent without that step; drafts still waiting when the
replay ends are approved then.
"""

from __future__ import annotations

import argparse
import base64
import json
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from data.generate.load import load as load_seed
from paytrail.channel.mock_whatsapp import parse_mock_payload
from paytrail.channel.webhook import ingest
from paytrail.db import repositories as repo
from paytrail.db.models import Message
from paytrail.db.session import session_scope
from paytrail.domain import clock
from paytrail.domain.enums import MessageState
from paytrail.knowledge import get_knowledge
from paytrail.orchestrator.scheduler import tick
from paytrail.outbox import outbox
from paytrail.read.sie_client import get_gateway
from paytrail.settings import ROOT

GOLD = ROOT / "data" / "gold"

# `--stage`: trips stopped just BEFORE their live demo moment (sim.demo_driver plays the rest live)
DEMO_STAGE = {
    "T11": lambda e: e["type"] == "image" and e.get("file", "").startswith("pod"),   # the first (unstamped) POD
    "T16": lambda e: e["type"] == "audio",                                           # the driver's "reached" note
    "T35": lambda e: e.get("file") == "remittance.jpg",                              # the payment advice
}


def staged_rest(gold: Path, code: str) -> list[dict]:
    """The events of a staged trip from its demo moment on (what the demo driver sends)."""
    events = [e for _, e, _ in load_events(gold, [code])]
    first = next(i for i, e in enumerate(events) if DEMO_STAGE[code](e))
    return events[first:]
REVIEW_MINUTES = 30


def load_events(gold: Path, trips: list[str] | None = None) -> list[tuple[str, dict, Path]]:
    """Trip messages plus clerk uploads (gold/uploads/<name>, e.g. F168). A subset run includes an
    upload only when it is named: --trips T05 T10 F168."""
    events = []
    folders = sorted((gold / "trips").iterdir()) + sorted((gold / "uploads").iterdir() if (gold / "uploads").exists() else [])
    for folder in folders:
        if trips and folder.name not in trips:
            continue
        for event in json.loads((folder / "events.json").read_text(encoding="utf-8")):
            events.append((folder.name, event, folder))
    events.sort(key=lambda e: e[1]["at"])
    return events


def to_payload(trip: str, index: int, event: dict, folder: Path) -> dict:
    payload = {"id": f"wamid.sim.{trip}.{index}", "from": event["from"], "type": event["type"], "ts": event["at"]}
    if event["type"] == "text":
        payload["text"] = event["text"]
    else:
        payload["media_b64"] = base64.b64encode((folder / event["file"]).read_bytes()).decode()
        payload["mime"] = event["mime"]
        payload["filename"] = event["file"]
        payload["text"] = event.get("caption")
    return payload


def mark_gstr1_reported(lr_no: str) -> None:
    with session_scope() as s:
        trip = repo.trip_by_lr(s, lr_no)
        bill = repo.bill_for_trip(s, trip.id) if trip else None
        if bill is not None:
            bill.gstr1_reported = True


def owner_claims_interest(lr_no: str) -> None:
    from paytrail.orchestrator.workflows import claim_interest

    with session_scope() as s:
        trip = repo.trip_by_lr(s, lr_no)
        bill_id = repo.bill_for_trip(s, trip.id).id
    claim_interest(bill_id=bill_id)


def demo_loop(gold: Path, code: str) -> str:
    """The draft a held demo trip stops at: the deduction reply, else the POD retake, else the bill."""
    import yaml

    exp = yaml.safe_load((gold / "trips" / code / "expected.yaml").read_text(encoding="utf-8"))
    if [d for d in exp.get("deductions") or [] if d.get("tag") != "MSMED_INTEREST_OMITTED"]:
        return "deduction"
    if exp.get("fault") in ("pod_missing_stamp", "faint_stamp"):
        return "pod_gate"
    return "bill"


def _held(s, hold: dict[str, str]) -> set[int]:
    """Ids of waiting drafts the persona must leave for the person giving the demo."""
    if not hold:
        return set()
    from paytrail.db.models import Trip

    codes = {t.id: t.code for t in s.scalars(select(Trip).where(Trip.code.in_(list(hold)))).all()}
    return {m.id for m in s.scalars(select(Message).where(Message.state == MessageState.AWAITING_APPROVAL,
                                                       Message.trip_id.in_(list(codes)))).all()
            if hold.get(codes[m.trip_id]) == m.loop}


def owner_approves(until: datetime | None = None, review_minutes: int = REVIEW_MINUTES,
                   hold: dict[str, str] | None = None) -> dict[str, int]:
    """Approve every waiting draft that is at least review_minutes old at `until` (None: all of them),
    except the held demo drafts. The clock is set to the moment the owner looks, so sent_at is realistic."""
    k, gw = get_knowledge(), get_gateway()
    cap = int(k.agents["review"]["max_auto_contest_inr"]) * 100
    wait = timedelta(minutes=review_minutes)
    stats = {"approved": 0, "opened_evidence_first": 0, "acknowledged_warning": 0, "refused": 0}
    with session_scope() as s:
        waiting = s.scalars(select(Message).where(Message.direction == "out",
                                                  Message.state == MessageState.AWAITING_APPROVAL)
                            .order_by(Message.created_at, Message.id)).all()
        held = _held(s, hold or {})
        for m in waiting:
            if m.id in held:
                continue
            looks_at = clock.aware(m.created_at) + wait
            if until is not None and looks_at > until:
                continue
            clock.set_now(looks_at)
            if m.loop in ("deduction", "followup") and m.max_amount > cap:
                outbox.open_evidence(s, m.id)
                stats["opened_evidence_first"] += 1
            if m.guard_warning:  # the persona reads the safety warning, as the real owner must
                outbox.acknowledge_warning(s, m.id, "owner-persona")
                stats["acknowledged_warning"] += 1
            try:
                outbox.approve(s, m.id, "owner-persona", k, gw)
                stats["approved"] += 1
            except outbox.ApprovalRefused:
                stats["refused"] += 1
    return stats


def replay(trips: list[str] | None = None, approve: bool = True, gold: Path = GOLD, verbose: bool = False,
           review_minutes: int = REVIEW_MINUTES, hold: list[str] | None = None, stage: bool = False) -> dict:
    """hold: demo trips (e.g. T11 T16 T20 T35, or T20:bill). Each replays until its demo draft waits for
    approval; that draft stays waiting and the trip's later events are not replayed."""
    events = load_events(gold, trips)
    held = {h.split(":")[0]: (h.split(":")[1] if ":" in h else demo_loop(gold, h)) for h in hold or []}
    stopped: set[str] = set()
    totals = {"events": 0, "approved": 0, "opened_evidence_first": 0, "acknowledged_warning": 0, "refused": 0}
    counters: dict[str, int] = {}

    def approvals(until: datetime | None) -> None:
        if approve:
            for key, value in owner_approves(until, review_minutes, held).items():
                totals[key] += value

    def check_stops() -> None:
        with session_scope() as s:
            from paytrail.db.models import Trip

            for m_id in _held(s, held):
                stopped.add(s.get(Trip, s.get(Message, m_id).trip_id).code)

    for trip, event, folder in events:
        if stage and trip in DEMO_STAGE and DEMO_STAGE[trip](event):
            stopped.add(trip)  # the demo driver plays this trip from here, live
        if trip in stopped:
            continue
        at = datetime.fromisoformat(event["at"])
        approvals(at)
        clock.set_now(at)
        counters[trip] = counters.get(trip, 0) + 1
        if event["type"] == "gstr1_reported":  # the clerk ticks the box on the dashboard
            mark_gstr1_reported(event["lr_no"])
        elif event["type"] == "owner_claims_interest":  # the owner clicks "Claim interest" on the bill
            owner_claims_interest(event["lr_no"])
        else:
            ingest(parse_mock_payload(to_payload(trip, counters[trip], event, folder)))
        tick()
        totals["events"] += 1
        if held:
            check_stops()
        if verbose:
            print(f"{event['at']}  {trip}  {event['type']:5}  {event.get('file') or event.get('text', '')[:50]}")
    approvals(None)
    clock.set_now(None)
    return totals


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--trips", nargs="*")
    parser.add_argument("--no-approve", action="store_true")
    parser.add_argument("--no-reset", action="store_true")
    parser.add_argument("--stage", action="store_true", help="stop T11, T16, T35 before their demo moments (sim.demo_driver)")
    parser.add_argument("--hold", nargs="*", default=[], help="demo trips whose demo draft stays waiting (T11 T16 T20:bill)")
    parser.add_argument("--review-minutes", type=int, default=REVIEW_MINUTES, help="how long a draft waits for the owner")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if not args.no_reset:
        print(load_seed(ROOT / "data" / "seed" / "seed.json"))
    print(replay(args.trips, approve=not args.no_approve, verbose=args.verbose, review_minutes=args.review_minutes, hold=args.hold,
                 stage=args.stage))


if __name__ == "__main__":
    main()
