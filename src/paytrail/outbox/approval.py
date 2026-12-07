"""Owner actions from WhatsApp buttons ('approve:12' / 'reject:12') or the dashboard."""

from __future__ import annotations

from sqlalchemy.orm import Session

from paytrail.knowledge import Knowledge
from paytrail.outbox.outbox import ApprovalRefused, acknowledge_warning, approve, reject
from paytrail.read.sie_client import SIEGateway


def handle_button(session: Session, payload: str, by: str, k: Knowledge, gateway: SIEGateway) -> str:
    action, _, raw_id = payload.partition(":")
    if not raw_id.isdigit():
        return "unknown action"
    message_id = int(raw_id)
    if action in ("approve", "approve_ack"):
        try:
            if action == "approve_ack":  # the button sits under the warning line in the same WhatsApp message
                acknowledge_warning(session, message_id, f"{by} (whatsapp)")
            approve(session, message_id, by, k, gateway)
            return f"draft {message_id} sent"
        except ApprovalRefused as error:
            return f"draft {message_id} not sent: {error}"
    if action == "reject":
        reject(session, message_id, by, "rejected on WhatsApp")
        from paytrail.orchestrator.jobs import dispatch

        dispatch("redraft", {"message_id": message_id}, key=f"redraft:{message_id}")
        return f"draft {message_id} rejected; a new draft will follow"
    return "unknown action"
