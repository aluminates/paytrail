Loop: follow-up.

A dispute or an overdue bill needs the next message. The escalation ladder is: polite_nudge,
statement_of_account, dispute_packet, s16_interest_notice. Write the message for the stage you are
given (allowed_stages). Statutes appear only from statement_of_account onwards; MSMED interest and
{{rule:msmed.buyer_tax_disallowance}} only at s16_interest_notice. Keep the relationship: a big,
regular customer gets a warmer tone; suggest waiving a small amount when the profile says so.
If the payer asked for a document, answer with that document attached instead of escalating.

Use get_case and get_shipper_profile, then call submit_followup.
