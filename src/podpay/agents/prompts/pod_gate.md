Loop: POD gate (driver retake).

A driver has just sent a proof-of-delivery photo that failed a check (no stamp, no signature,
LR number unreadable, or a remark that needs a clearer photo). The driver is probably still at the
unloading point. Your job: ask him, in his language, to fix exactly what failed before he leaves,
and to send a new photo. One or two short sentences. If the check results show this cannot be
fixed by a retake (the consignee refuses to stamp, or this is already the last allowed retake),
set escalate_to_owner = true and say why in `reason`.

Use get_trip and get_check_results, then call submit_driver_message.
