# POD to Payment Agent

**WhatsApp-native receivables agent for small Indian truck operators.**
Turns a proof of delivery (POD) into a freight bill, checks every shipper deduction against evidence and Indian tax and legal rules, and escalates unpaid dues, with a human approving each step.

> Not legal, tax, or financial advice. Rules are encoded with explicit `status` and `effective_from` fields; verify against primary sources before relying on them.

## Why

Operators with 1-10 trucks rarely lose money for lack of documents. They lose it to short-pays, disputed weights, unpaid detention, wrongly deducted TDS, and 45-90 day payment waits. Existing tools target enterprise shippers or ERP-equipped transporters. Vasooli is built for the owner who works from a phone, in a vernacular language, on WhatsApp.

## What it does

1. **Intake**: photos and voice notes of the LR/bilty, POD, weighbridge slip and e-way bill, via WhatsApp (Hindi, Kannada, English).
2. **POD check**: stamp, signature, date and legibility; handwritten remarks (e.g. "2 bags short") are OCR'd and classified. A stamped POD with no remark is "clean".
3. **Freight bill**: generated per GTA registration status and tax mode (RCM 5%, FCM 5%, FCM 18%).
4. **Remittance reconciliation**: compares payment advice with the bill and assigns a reason code to each deduction (shortage, damage, detention, TDS, rate difference, late penalty, and so on).
5. **Contest or accept**: each short-pay gets a validity score and a recommendation.
6. **Evidence packet**: one PDF plus a WhatsApp summary, with every file hashed (SHA-256) for tamper evidence.
7. **Escalation ladder**: nudge, statement of account, dispute packet, MSMED s.16 interest notice, MSME ODR filing, with an optional TReDS/financing path.

## Rules encoded

| Area | Rule |
|---|---|
| TDS exemption | s.393(4) transporter declaration (ten or fewer goods carriages at any time in the tax year) |
| TDS on GST | Circular 23/2017 (no TDS on separately shown GST) |
| TDS rounding | Nearest ₹10 (s.516), tolerance configurable |
| GST | GTA registration exemption, RCM/FCM bill templates, detention classification risk flag |
| E-way bill | Validity by distance, 180/360-day limits, expiry flagged |
| Carriage by Road Act | s.16 180-day notice, limited to loss/damage claims (*Essemm Logistics v. Darcl*) |
| MSMED | ss.15-16 45-day cap, interest at 3x Bank Rate compounded monthly, Udyam required |
| Detention | Claimable only with a rate confirmation, LR terms, or paid precedent; otherwise a goodwill request |

Every rule lives in `rules/*.yaml` with `status` (`official` | `secondary` | `unresolved`), `effective_from`, and `verify_against` fields.

## Architecture

```
WhatsApp --> intake --> OCR/classify --> case store
                                          |
        rules engine (YAML) <-------------+
                |
        reconcile --> reason codes --> validity score
                |
        evidence packet (SHA-256) --> draft message --> human approval --> send
```

## Evidence integrity

Every stored artifact (image, PDF, JSON) is hashed with **SHA-256** at ingestion. The hash, timestamp and source are recorded in the case log and printed in the evidence packet. Hashes prove integrity, not authorship.

## Project layout

```
rules/        YAML rule sets with status and effective dates
agent/        conversation, drafting and escalation logic
ingest/       WhatsApp webhook, OCR, document classification
reconcile/    remittance parsing, reason codes, scoring
packets/      evidence packet builder
mock/         synthetic e-way bills, LRs, remittance advices
tests/
```

## Getting started

```bash
git clone https://github.com/<you>/vasooli.git
cd pod-to-payment
cp .env.example .env     # add WhatsApp and model API credentials
# install dependencies and run per your stack
```


## Known gaps

- Gazette wording for the Income-tax Act 2025 provisions not yet verified.
- No prescribed form found for the transporter declaration.
- GST treatment of detention unresolved.
- MSMED (Amendment) Act 2026 dispute sections 8-10 not yet in force.


Submission for Superlinked hackathon, Dec 2026.
