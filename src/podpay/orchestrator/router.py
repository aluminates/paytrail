"""Which workflow or agent handles what (documentation in code; the dispatch lives in workflows)."""

ROUTES = {
    "driver photo: POD": "verify_pod -> pass: build_bill | retake: POD gate agent | review: clerk",
    "driver photo: LR / e-way bill / invoice": "cross_match -> mismatch: clerk",
    "driver photo: gate pass": "gate_in / gate_out events (detention bracketing)",
    "driver voice note / text": "Whisper -> MADLAD -> Decide intent -> reached / unloading / released events",
    "shipper or clerk: payment advice": "process_remittance -> tag, refine, evaluate -> deduction agent",
    "shipper text": "guard -> Decide reply class -> follow-up agent",
    "owner button": "approve (outbox sends) | reject (redraft)",
    "scheduler": "follow-up dates, overdue bills -> follow-up agent",
}
