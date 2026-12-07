"""Time-lapse simulator: replays the gold trips' WhatsApp messages on one shared clock, through
the same webhook path as production, with an owner persona that approves drafts.

  python -m sim.timelapse                    # all gold trips and uploads, mock SIE + mock LLM (from .env)
  python -m sim.timelapse --trips T16 T20    # a subset
  python -m sim.timelapse --no-approve       # leave every draft waiting (see the approval queue)

The owner persona approves every draft that passed the checks; for amounts above the review
limit it first opens the evidence, as the real owner must. Nothing is sent without that step.
"""

from __future__ import annotations

import argparse
import base64
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from data.generate.load import load as load_seed
from podpay.channel.mock_whatsapp import parse_mock_payload
from podpay.channel.webhook import ingest
from podpay.db import repositories as repo
from podpay.db.models import Message
from podpay.db.session import session_scope
from podpay.domain import clock
from podpay.domain.enums import MessageState
from podpay.knowledge import get_knowledge
from podpay.orchestrator.scheduler import tick
from podpay.outbox import outbox
from podpay.read.sie_client import get_gateway
from podpay.settings import ROOT

GOLD = ROOT / "data" / "gold"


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
    from podpay.orchestrator.workflows import claim_interest

    with session_scope() as s:
        trip = repo.trip_by_lr(s, lr_no)
        bill_id = repo.bill_for_trip(s, trip.id).id
    claim_interest(bill_id=bill_id)


def owner_approves() -> dict[str, int]:
    k, gw = get_knowledge(), get_gateway()
    cap = int(k.agents["review"]["max_auto_contest_inr"]) * 100
    stats = {"approved": 0, "opened_evidence_first": 0, "refused": 0}
    with session_scope() as s:
        waiting = s.scalars(select(Message).where(Message.direction == "out",
                                                  Message.state == MessageState.AWAITING_APPROVAL)).all()
        for m in waiting:
            if m.loop in ("deduction", "followup") and m.max_amount > cap:
                outbox.open_evidence(s, m.id)
                stats["opened_evidence_first"] += 1
            try:
                outbox.approve(s, m.id, "owner-persona", k, gw)
                stats["approved"] += 1
            except outbox.ApprovalRefused:
                stats["refused"] += 1
    return stats


def replay(trips: list[str] | None = None, approve: bool = True, gold: Path = GOLD, verbose: bool = False) -> dict:
    events = load_events(gold, trips)
    totals = {"events": 0, "approved": 0, "opened_evidence_first": 0, "refused": 0}
    counters: dict[str, int] = {}
    for trip, event, folder in events:
        clock.set_now(datetime.fromisoformat(event["at"]))
        counters[trip] = counters.get(trip, 0) + 1
        if event["type"] == "gstr1_reported":  # the clerk ticks the box on the dashboard
            mark_gstr1_reported(event["lr_no"])
        elif event["type"] == "owner_claims_interest":  # the owner clicks "Claim interest" on the bill
            owner_claims_interest(event["lr_no"])
        else:
            ingest(parse_mock_payload(to_payload(trip, counters[trip], event, folder)))
        tick()
        totals["events"] += 1
        if approve:
            for key, value in owner_approves().items():
                totals[key] += value
        if verbose:
            print(f"{event['at']}  {trip}  {event['type']:5}  {event.get('file') or event.get('text', '')[:50]}")
    clock.set_now(None)
    return totals


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--trips", nargs="*")
    parser.add_argument("--no-approve", action="store_true")
    parser.add_argument("--no-reset", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if not args.no_reset:
        print(load_seed(ROOT / "data" / "seed" / "seed.json"))
    print(replay(args.trips, approve=not args.no_approve, verbose=args.verbose))


if __name__ == "__main__":
    main()
