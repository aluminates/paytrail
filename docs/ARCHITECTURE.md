# Architecture (code map)

The design doc with diagrams: "POD-to-Payment: Problem Statement, Data and Architecture"
(https://claude.ai/artifact/X92vmiJyz7qAXEUCVshEFL). This page maps it to the code.

## Five layers

| Layer | Code | Rule |
| --- | --- | --- |
| 1 Intake | `channel/` (webhook, mock + Cloud API), `orchestrator/` (jobs, state machine, scheduler) | Dedupe by message id, store media by sha256, never decide |
| 2 Read | `read/` — `sie_client.py` is the only module that calls SIE | Cache, retry, fallback, log every call |
| 3 Check | `verify/`, `billing/`, `deductions/`, `relationship/` | Deterministic; reads every number from `knowledge/` |
| 4 Draft | `agents/` — `runtime.py` loop, `tools.py` read-only, `schemas.py` submit shapes | Claude chooses and words; the verifier allows; the draft checker blocks |
| 5 Approve | `outbox/` — the only module that sends | Owner approval, exactly-once send, PII unmasked only here |

## Seven loops

| Loop | Where | Repeats until |
| --- | --- | --- |
| Driver retake | `workflows.verify_pod` → `agents/pod_gate.py` | POD passes, or the owner after 2 retakes |
| Shipper reply | `workflows.shipper_reply` → `agents/followup.py` | Settled, waived or handed to the owner |
| Follow-up timer | `scheduler.tick` → `workflows.followup_due` | A reply arrives or the ladder ends |
| Owner edit/reject | `outbox/approval.py` → `workflows.redraft` | Approved |
| Draft checker | `agents/runtime.py` (one revision) + `outbox.prepare` | Every number and rule id matches |
| Human review | `ReviewItem` rows; clerk corrections are new `ExtractedField` rows | Field corrected, checks rerun |
| Agent tool loop | `agents/runtime.py` | The verifier allows a verdict, within `max_steps` |

## How a deduction is decided

1. `read/decide.py` + `deductions/classify.py`: SIE Decide picks the family (tds, shortage, charges...) from the reason text.
2. `verify/engine.py refine()`: the evidence picks the exact tag (which TDS case, which shortage case; any other LR → cross-LR).
3. `verify/engine.py evaluate()`: the tag's handler runs the checks and returns allowed verdicts with amounts.
4. `agents/deduction.py`: Claude picks among allowed verdicts and writes one reply with `{{fact:...}}` / `{{rule:...}}` placeholders.
5. `verify/draft_check.py`: any digit, unknown fact, judgement rule or unflagged background rule blocks the draft.
6. `outbox/`: guard, English gloss, owner approval, send.
