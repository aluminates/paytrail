# Paytrail TODO

This is the concise implementation and validation backlog for the hackathon submission. Items
marked **before production** are not required to run the mock demo, but must be addressed before
using the system with real operators or customer data. Legal research questions are tracked in
[knowledge/gaps.md](knowledge/gaps.md).

## Submission and demo readiness

- [ ] Check the official Infer-a-thon Track 1 brief and judging weights against the demo; record
  any required scope changes. This is still listed as open item G-A1 in
  [knowledge/gaps.md](knowledge/gaps.md).
- [ ] Run `make verify`, `make test`, `make scorecard`, and `make scorecard-fcm` on the exact
  submission commit; retain the resulting scorecards for the demo.

## Model and data validation

- [ ] Run `make smoke-sie` and `make live-read` on representative, consented POD/LR photos and
  Kannada/Hindi voice notes; record actual reading results and model versions in
  [MODELS.md](MODELS.md).
- [ ] Expand live end-to-end validation beyond the successful T20 run. Run `make live-trips`
  before attempting `make live-all`; inspect misses, blocked drafts, and model call costs.
- [ ] Kannada handwriting and faint/smudged POD stamps remain known reading limitations. Measure
  these against real samples; preserve the human-review/retake path when confidence is low. T38
  is the intentionally documented faint-stamp miss in the gold set.
- [ ] Add support and tests for remittance layouts beyond the current SAP-like format. Unknown
  layouts must continue to be sent to clerk review rather than guessed.
- [ ] Extract timestamps from weighbridge slips and assess them as an independent detention
  evidence source (G-P7).

## WhatsApp Cloud API

- [ ] Implement approved WhatsApp template messages for business-initiated sends outside the
  customer-service window (G-P4).
- [ ] Implement Cloud API media upload and attachment sending. The current Cloud sender accepts
  attachment IDs but sends text only.
- [ ] Complete an end-to-end test using Meta test numbers, webhook signature verification, inbound
  text/media, owner approval, and outbound delivery. The current provider is a hackathon draft,
  not a production-ready deployment.

## Data and production readiness

- [ ] Add Alembic migrations instead of relying on `create_all`.
- [ ] Finish row-level security for child tables and add the operator ownership keys needed to
  enforce it (G-P5).
- [ ] Before using real driver/customer data, complete privacy, consent, access-control, retention,
  and deployment reviews. Use only synthetic or explicitly consented data during development.
- [ ] Resolve the revised GST invoice serial-number question with a CA before relying on
  superseded invoice versions in production (G-P8).
- [ ] Have a CA review every `secondary`, `background`, and `judgement` rule before production;
  see [knowledge/gaps.md](knowledge/gaps.md), including the place-of-supply item G-B19.

## Pilot and product validation

- [ ] Validate the workflow with transport operators and real remittances before making recovery
  or willingness-to-pay claims. Track operator-approved disputes and actual recovered amounts.

