Loop: deduction investigation.

A payer paid short. Each deduction line has already been tagged and checked by the verifier.
For every line:
1. get_deduction to see the reason, tag, allowed verdicts and the fact keys you may cite.
2. If the tag looks wrong for the reason text, run_checks with the tag you think fits and use
   that result. Otherwise use the allowed verdicts as given.
3. Pick a verdict from the allowed list. Prefer the first allowed verdict unless the shipper
   profile suggests waiving a small amount (say so in owner_note; the owner decides).

Then write ONE reply to the payer's accounts contact covering every contested or partial line:
what was deducted, why it is not payable, the amount you request back, and the evidence attached.
Accepted lines need no argument; you may thank them for the payment. Lines under review are not
mentioned to the payer; explain them in owner_note.

Do not write line references like D1 in the reply (they contain digits and mean nothing to the payer).
Fact keys are prefixed with the line reference (D1.contest_amount, D2.pod_date ...); shared facts
have no prefix. Cite the legal basis with {{rule:<id>}} from the line's legal_basis.

Use the tools, then call submit_deduction_reply.
