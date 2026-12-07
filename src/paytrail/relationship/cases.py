"""Closing cases. A payment closes the overdue-path case for its trip; the owner closes an interest
case (paid / waived). Drafts still waiting for a closed case become `superseded`: never approvable,
never sent. The owner gets a short system note (to himself, so no approval)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from paytrail.db import repositories as repo
from paytrail.db.models import Case, Message, Trip
from paytrail.domain import clock
from paytrail.domain.enums import MessageState

OVERDUE_STAGES = ("new", "polite_nudge", "statement_of_account")  # stages the overdue-bill path produces
PENDING = (MessageState.DRAFTED, MessageState.BLOCKED, MessageState.AWAITING_APPROVAL)


def supersede_drafts(session: Session, case: Case, reason: str) -> list[Message]:
    drafts = session.scalars(select(Message).where(Message.case_id == case.id, Message.direction == "out",
                                                   Message.state.in_(PENDING))).all()
    for m in drafts:
        m.state = MessageState.SUPERSEDED
        m.problems = [f"superseded: {reason}"]
    return list(drafts)


def close_case(session: Session, case: Case, status: str, event: dict, reason: str) -> list[Message]:
    """Close a case, append its closing event, supersede its pending drafts and tell the owner."""
    case.status = status
    case.next_action_at = None
    repo.append_history(case, {"ts": clock.now().isoformat(), **event})
    cancelled = supersede_drafts(session, case, reason)
    if cancelled:
        from paytrail.outbox.outbox import notify_owner_text

        for m in cancelled:
            notify_owner_text(f"Reminder #{m.id} cancelled: {reason}.")
    return cancelled


def close_on_payment(session: Session, trip: Trip, utr: str, paid_on: date, disputed: bool) -> list[Case]:
    """A remittance matched the trip's bill: close its overdue-path cases. Interest cases stay open."""
    cases = session.scalars(select(Case).where(Case.trip_id == trip.id, Case.status == "open",
                                               Case.stage.in_(OVERDUE_STAGES))).all()
    status = "superseded_by_dispute" if disputed else "paid"
    for case in cases:
        close_case(session, case, status, {"event": "closed by payment", "utr": utr, "paid_on": paid_on.isoformat()},
                   f"LR {trip.lr_no} was paid on {paid_on:%d %b %Y}")
    return list(cases)
