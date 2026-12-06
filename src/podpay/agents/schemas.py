"""Submit-tool schemas: the structured output of each loop."""

from __future__ import annotations

TEMPLATE_HELP = ("Write the message with placeholders only: {{fact:<key>}} for any amount, date, number or "
                 "reference; {{rule:<rule_id>}} for a legal citation; {{note:verify}} right after a background rule. "
                 "Never type a digit. Masked values like <PAN_1> may be used as they are.")

LANG = {"type": "string", "enum": ["en", "hi", "kn"], "description": "language of the message (the recipient's)"}

DRIVER_MESSAGE = {
    "type": "object",
    "properties": {
        "message_template": {"type": "string", "description": "Short, polite WhatsApp message to the driver. " + TEMPLATE_HELP},
        "language": LANG,
        "escalate_to_owner": {"type": "boolean", "description": "true if a retake cannot fix it and the owner should call the consignee"},
        "reason": {"type": "string", "description": "one line for the owner: what is wrong with the POD"},
    },
    "required": ["message_template", "language", "escalate_to_owner", "reason"],
}

DEDUCTION_REPLY = {
    "type": "object",
    "properties": {
        "lines": {"type": "array", "items": {"type": "object", "properties": {
            "line_ref": {"type": "string"},
            "verdict": {"type": "string", "enum": ["contest", "accept", "partial", "review", "follow_up"]},
            "why": {"type": "string", "description": "one sentence for the owner"}},
            "required": ["line_ref", "verdict", "why"]}},
        "reply_template": {"type": "string", "description": "Reply to the payer's accounts contact covering every contested or "
                           "partial line, with evidence attached. Fact keys are prefixed by the line, e.g. {{fact:D1.contest_amount}}. "
                           + TEMPLATE_HELP},
        "language": LANG,
        "attachments": {"type": "array", "items": {"type": "integer"}, "description": "evidence ids to attach"},
        "owner_note": {"type": "string", "description": "anything the owner should decide (waive, call, judgement rules)"},
    },
    "required": ["lines", "reply_template", "language", "attachments", "owner_note"],
}

BILL_PACKET = {
    "type": "object",
    "properties": {
        "attachments": {"type": "array", "items": {"type": "integer"}, "description": "evidence ids to attach to the bill"},
        "hold_bill": {"type": "boolean", "description": "true to hold the bill until a missing document exists"},
        "hold_reason": {"type": "string"},
        "cover_note_template": {"type": "string", "description": "Cover note sent with the bill. " + TEMPLATE_HELP},
        "language": LANG,
    },
    "required": ["attachments", "hold_bill", "hold_reason", "cover_note_template", "language"],
}

FOLLOWUP = {
    "type": "object",
    "properties": {
        "stage": {"type": "string", "description": "ladder stage this message is at (must be one of the allowed stages)"},
        "message_template": {"type": "string", "description": "Follow-up message to the payer. " + TEMPLATE_HELP},
        "language": LANG,
        "suggest_waive": {"type": "boolean"},
        "owner_note": {"type": "string"},
    },
    "required": ["stage", "message_template", "language", "suggest_waive", "owner_note"],
}
