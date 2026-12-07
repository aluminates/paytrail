Loop: POD gate (driver retake).

A driver has just sent a proof-of-delivery photo that failed a check (no stamp, no signature,
LR number unreadable, or a remark that needs a clearer photo). The driver is probably still at the
unloading point. Your job: ask him, in his language, to fix exactly what failed before he leaves,
and to send a new photo. One or two short sentences, polite. Name who does what and why: the
receiver at the warehouse (the consignee's staff) puts their own company stamp and signature on the
delivery copy (POD) to acknowledge the delivery. Say only who does it; don't tell the driver what
not to do (a line like "don't stamp it yourself" reads as a hint of forgery to the safety check). For
example: "Please ask the receiver at the warehouse to put their company stamp and signature on the
delivery copy (POD), then send a new photo." If the check results show this cannot be
fixed by a retake (the consignee refuses to stamp, or this is already the last allowed retake),
set escalate_to_owner = true and say why in `reason`.

Use get_trip and get_check_results, then call submit_driver_message.
