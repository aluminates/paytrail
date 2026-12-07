from __future__ import annotations

from enum import StrEnum


class TripState(StrEnum):
    BOOKED = "booked"
    LOADING = "loading"
    IN_TRANSIT = "in_transit"
    REACHED = "reached"
    UNLOADING = "unloading"
    DELIVERED = "delivered"          # POD received, not yet verified
    POD_RETAKE = "pod_retake"        # POD failed a check; driver asked to fix it
    POD_VERIFIED = "pod_verified"
    BILLED = "billed"
    SUBMITTED = "submitted"
    PAID = "paid"
    SHORT_PAID = "short_paid"
    DISPUTED = "disputed"
    REVIEW = "review"                # a person must look before anything moves
    CLOSED = "closed"


class DocType(StrEnum):
    LR = "lr"
    POD = "pod"
    EWAY_BILL = "eway_bill"
    INVOICE = "invoice"
    REMITTANCE = "remittance"
    GATE_PASS = "gate_pass"
    WEIGHBRIDGE = "weighbridge"
    DECLARATION = "s393_4_declaration"
    FORM_168 = "form_168"
    UNKNOWN = "unknown"


class Verdict(StrEnum):
    CONTEST = "contest"
    ACCEPT = "accept"
    PARTIAL = "partial"
    REVIEW = "review"
    FOLLOW_UP = "follow_up"


class CheckOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    REVIEW = "review"
    INFO = "info"


class MessageState(StrEnum):
    DRAFTED = "drafted"
    BLOCKED = "blocked"                  # draft checker or guard found a problem
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    SENT = "sent"
    SUPERSEDED = "superseded"            # its case closed (e.g. paid) before approval: never sent


class TaxMode(StrEnum):
    RCM5 = "RCM5"
    FCM5 = "FCM5"
    FCM18 = "FCM18"
    EXEMPT = "EXEMPT"


class EventType(StrEnum):
    MESSAGE_IN = "message_in"
    REACHED = "reached"
    GATE_IN = "gate_in"
    UNLOAD_START = "unloading_started"
    RELEASED = "released"
    GATE_OUT = "gate_out"
    FASTAG = "fastag"
    POD_RECEIVED = "pod_received"
    STATE_CHANGED = "state_changed"
    REMITTANCE = "remittance"
    SHIPPER_REPLY = "shipper_reply"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    DEAD = "dead"
