"""Time-driven work: follow-up dates, overdue bills (MSMED 45-day clock). The worker calls
tick() every minute; the simulator calls it as it moves the clock."""

from __future__ import annotations

from sqlalchemy import select

from paytrail.billing.bill import contract_for
from paytrail.db.models import Bill, Case, Trip
from paytrail.db.session import session_scope
from paytrail.domain import clock
from paytrail.knowledge import get_knowledge
from paytrail.orchestrator.jobs import dispatch
from paytrail.verify.msmed import due_date


def tick(now=None) -> dict[str, int]:
    now = now or clock.now()
    k = get_knowledge()
    due_cases, overdue_bills = [], []
    with session_scope() as session:
        for case in session.scalars(select(Case).where(Case.status == "open")).all():
            if case.next_action_at and clock.aware(case.next_action_at) <= now:
                due_cases.append(case.id)
        for bill in session.scalars(select(Bill).where(Bill.status == "submitted")).all():
            trip = session.get(Trip, bill.trip_id)
            contract = contract_for(session, trip)
            if trip.accepted_on and contract:
                if now.date() > due_date(trip.accepted_on, contract.credit_days, contract.written_agreement, k):
                    overdue_bills.append(bill.id)
    for case_id in due_cases:
        dispatch("followup_due", {"case_id": case_id}, key=f"followup:{case_id}:{now.date()}")
    for bill_id in overdue_bills:
        dispatch("open_overdue_case", {"bill_id": bill_id}, key=f"overdue:{bill_id}")
    return {"followups": len(due_cases), "overdue_bills": len(overdue_bills)}
