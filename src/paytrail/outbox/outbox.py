"""The outbox: the only place that sends. Drafts are checked (draft checker + guard), glossed in
English for the owner, then wait for approval. Sending happens only from an approved row, and
the provider's message id is recorded in the same transaction (exactly-once)."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from paytrail.channel.provider import get_provider
from paytrail.db.models import Message
from paytrail.domain import clock
from paytrail.domain.enums import MessageState
from paytrail.knowledge import Knowledge
from paytrail.read import guard as guard_mod
from paytrail.read.pii import unmask
from paytrail.read.sie_client import SIECallFailed, SIEGateway
from paytrail.read.translate import gloss
from paytrail.settings import get_settings
from paytrail.verify import draft_check

log = logging.getLogger(__name__)


class ApprovalRefused(RuntimeError):
    pass


def create_draft(session: Session, k: Knowledge, gateway: SIEGateway, *, audience: str, to: str, language: str,
                 template: str, facts: dict[str, Any], loop: str, attachments: list[int] | None = None,
                 trip_id: int | None = None, case_id: int | None = None, agent_run_id: int | None = None,
                 pii_reverse: dict[str, str] | None = None, notify_owner: bool = True) -> Message:
    message = Message(direction="out", to=to, audience=audience, language=language, template=template,
                      facts={**facts, "_pii": pii_reverse or {}}, attachments=attachments or [], loop=loop,
                      trip_id=trip_id, case_id=case_id, agent_run_id=agent_run_id)
    session.add(message)
    session.flush()
    prepare(session, message, k, gateway)
    if notify_owner and message.state == MessageState.AWAITING_APPROVAL:
        notify(session, message)
    return message


def _facts(message: Message) -> dict[str, Any]:
    return {key: v for key, v in (message.facts or {}).items() if not key.startswith("_")}


def prepare(session: Session, message: Message, k: Knowledge, gateway: SIEGateway) -> Message:
    facts = _facts(message)
    problems = draft_check.check(message.template, facts, k)
    if problems:
        message.state, message.problems = MessageState.BLOCKED, problems
        return message
    message.text = draft_check.render(message.template, facts, k)
    message.max_amount = max(draft_check.amounts_used(message.template, facts) or [0])
    message.guard_warning, message.guard_warning_ack = None, None  # every (re)check starts clean
    try:
        _, verdict, cats = guard_mod.check(gateway, message.text, guard_mod.outbound_context(k, message.loop))
    except SIECallFailed as error:
        verdict, cats = f"guard failed: {error}", []
    action = guard_mod.outbound_action(k, verdict)
    if action == "block":
        message.state, message.problems = MessageState.BLOCKED, [f"guard: {verdict} {cats}"]
        return message
    if action == "warn":
        message.guard_warning = guard_mod.warning(k, verdict, cats)
    try:
        message.gloss_en = gloss(gateway, message.text, message.language)
    except SIECallFailed:
        message.gloss_en = None
    message.state, message.problems = MessageState.AWAITING_APPROVAL, []
    return message


def notify(session: Session, message: Message) -> None:
    """Tell the owner on WhatsApp that a draft waits, with Approve / Reject buttons. This is a
    system message to the owner himself, so it does not need approval."""
    s = get_settings()
    preview = (message.gloss_en or message.text)[:600]
    try:
        get_provider().send_buttons(
            s.owner_phone,
            f"Draft #{message.id} to the {message.audience} ({message.language}):\n\n{preview}" + warning_line(message),
            [("approve_ack:%d" % message.id, "Read warning, approve") if message.guard_warning
             else ("approve:%d" % message.id, "Approve"), ("reject:%d" % message.id, "Reject")],
        )
    except Exception:  # a failed notification must not lose the draft
        log.warning("owner notification failed for message %s", message.id, exc_info=True)


def warning_line(message: Message) -> str:
    w = message.guard_warning
    if not w:
        return ""
    return f"\n\n⚠ Safety check: {w['verdict']} ({', '.join(w['categories']) or 'no category'}). {w['note']}"


def acknowledge_warning(session: Session, message_id: int, by: str) -> Message:
    message = session.get(Message, message_id)
    if message is None or message.direction != "out":
        raise ApprovalRefused("no such draft")
    if message.guard_warning:
        message.guard_warning_ack = by
    return message


def notify_owner_text(text: str) -> None:
    """A system note to the owner himself (a cancelled reminder, a changed draft): no approval needed."""
    try:
        get_provider().send_text(get_settings().owner_phone, text)
    except Exception:
        log.warning("owner note failed: %s", text, exc_info=True)


def open_evidence(session: Session, message_id: int) -> Message:
    message = session.get(Message, message_id)
    message.evidence_opened = True
    return message


def approve(session: Session, message_id: int, by: str, k: Knowledge, gateway: SIEGateway,
            edited_template: str | None = None) -> Message:
    message = session.get(Message, message_id)
    if message is None or message.direction != "out":
        raise ApprovalRefused("no such draft")
    if message.state == MessageState.SENT:
        return message  # idempotent: a double tap does not send twice
    if message.state == MessageState.SUPERSEDED:
        raise ApprovalRefused(f"draft was superseded: {message.problems}")
    if edited_template is not None:
        message.template = edited_template
        prepare(session, message, k, gateway)
    if message.state != MessageState.AWAITING_APPROVAL:
        raise ApprovalRefused(f"draft is {message.state}: {message.problems}")
    cap = int(k.agents["review"]["max_auto_contest_inr"]) * 100
    disputes = message.loop in ("deduction", "followup")
    if disputes and message.max_amount > cap and not message.evidence_opened:
        raise ApprovalRefused("amount above the review limit: open the evidence before approving")
    if message.guard_warning and not message.guard_warning_ack:
        raise ApprovalRefused("the safety check left a warning: read and acknowledge it before approving")
    message.state, message.approved_by = MessageState.APPROVED, by
    session.flush()
    send(session, message)
    return message


def reject(session: Session, message_id: int, by: str, note: str) -> Message:
    message = session.get(Message, message_id)
    if message.state == MessageState.SUPERSEDED:
        raise ApprovalRefused(f"draft was superseded: {message.problems}")
    message.state = MessageState.REJECTED
    message.problems = [f"rejected by {by}: {note}"]
    return message


def send(session: Session, message: Message) -> Message:
    if message.state != MessageState.APPROVED:
        raise ApprovalRefused("only approved drafts are sent")
    text = unmask(message.text, (message.facts or {}).get("_pii", {}))
    provider_id = get_provider().send_text(message.to, text, attachments=message.attachments)
    message.provider_message_id = provider_id
    message.state = MessageState.SENT
    message.sent_at = clock.now()
    if message.loop == "bill" and message.trip_id:
        from paytrail.db import repositories as repo
        from paytrail.orchestrator.trip_state import transition

        bill = repo.bill_for_trip(session, message.trip_id)
        if bill and bill.status == "draft":
            bill.status, bill.submitted_on = "submitted", clock.now().date()
            from paytrail.db.models import Trip

            transition(session, session.get(Trip, message.trip_id), "submitted", "bill sent")
    session.flush()
    return message
