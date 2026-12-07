# Open gaps (v2, 5 Dec 2026)

Closed in round 2: G-B3 (annual declaration before the first payment), G-B4 (s.516, ₹10), G-B7 (Notif. 5/2017 still applies), G-B8 (Bank Rate 6.25%, official), G-B12 (180/360-day e-way bill rules), G-B14 (Essemm v. Darcl, (2023) 9 SCC 753), G-B15 (unregistered GTA issues LR + bill), G-B16 (non-audit individual/HUF payers are exempt).

| Id | Gap | Affects | Status |
| --- | --- | --- | --- |
| G-A1 | Track 1 judging weights and SIE-use requirement (brief released 5 Dec) | scope | **check brief now** |
| G-A2 | Kannada OCR in any SIE OCR model; handwriting accuracy on bilties | read.py | day-1 smoke test |
| G-A3 | Exact ids: `ibm-granite/granite-guardian-3.0-2b`, `google/owlv2-base-patch16-ensemble`, `IDEA-Research/grounding-dino-base` | sie_models.yaml | **closed 6 Dec** (SIE repo) |
| G-B1 | Official Gazette text of s.393, s.397(2), s.37(2)(g), s.58, s.516 (only secondary reproductions read) | tds.yaml, msmed.yaml | secondary |
| G-B2 | Any prescribed form for the s.393(4) declaration (none found; never cite one) | tds.exemption.transporter | unresolved |
| G-B5 | Re-issue of CBDT Circular 23/2017 under the 2025 Act | tds.base.excludes_gst | secondary |
| G-B4b | Does s.516 rounding apply to each TDS deduction? (tolerance ₹10 used) | tds.rounding | unresolved |
| G-B6 | GST on detention: no ruling; departmental view of 18% as rental | gst.gta.detention | judgement |
| G-B8b | s.16 interest: Bank Rate on the appointed day vs a running rate | msmed.interest | unresolved |
| G-B9 | Gazette date and scope of S.O. 5575(E); assent 13 Aug vs 7 Aug 2026 | msmed.recovery | secondary |
| G-B10 | Trader exclusion after the 2026 amendment | msmed.eligibility | background |
| G-B11 | MSME Form I still in force | msmed.buyer_disclosure | background |
| G-B12b | E-way bill "day" definition and the Part B rules (from memory) | doc.eway_bill | background |
| G-B13 | Indian case law on detention without a contract (none found) | contract.detention | unresolved |
| G-B14b | Carriage by Road Act s.10(2) wording; whether 1–10 truck owners must register as common carriers under the 2011 Rules | carriage.* | unresolved |
| G-B17 | Rule 46 invoice fields, s.31(3)(f), Circular 178/10/2022 (all from memory) | gst.credit_note, gst.gta.unregistered_documents | background |
| G-B18 | Whether GST TDS under s.51 applies to RCM GTA supplies to government/PSU payers | gst.tds_s51 | judgement |
| G-B19 | Place of supply for GTA and the CGST+SGST / IGST split | gst.place_of_supply.transport | Rule implemented per IGST s.12(8); status secondary; the CBIC sources could not be fetched (`accessed: null`); needs a CA check before real FCM bills. |
| G-C1 | Real deduction wording and remittance formats from pilot shippers | D7, D8 | needs pilot data |
| G-C2 | Fertiliser and FMCG shortage tolerances | SHORTAGE_WITHIN_TOLERANCE | learn per shipper |

**Before production, a CA reviews every rule whose status is `secondary`, `background` or `judgement`.**

## Implementation gaps (draft code, 6 Dec)

| Id | Gap | Where |
| --- | --- | --- |
| G-P1 | Live LLM works (azure_openai gpt-6-luna on the Responses API: `make smoke-llm`, `make live-one` T20 pass, 7 Dec); live SIE and `make live-trips` not yet run; Claude on Foundry wired, not called. The dev laptop's Netskope proxy intercepts HTTPS: fixed with `TLS_TRUST=system` (`make check-tls`) | `make smoke-sie`, `make smoke-llm`, `make live-one` |
| G-P2 | Remittance layouts beyond the SAP-like one | `deductions/remittance.py` |
| G-P3 | ~~Non-English POD remarks: translate before classifying~~ **closed 7 Dec**: MADLAD `remark_en` before classifying; T25 now correct in mock (live depends on MADLAD) | `read/pipeline.py`, `verify/pod.py` |
| G-P4 | WhatsApp template messages outside the 24-hour window | `channel/whatsapp_cloud.py` |
| G-P5 | Alembic migrations; row-level security on child tables | `db/` |
| G-P6 | ~~Form 168 upload and reconciliation~~ **closed 7 Dec**: clerk upload (CSV, text-layer PDF, scanned PDF via SIE OCR) → per payer and quarter reconciliation after the Form 140 due date → TDS_NOT_IN_168 follow-up (R3); a garbled PDF goes to review | `deductions/form168.py`, `read/pdf.py`, `orchestrator/workflows.py` |
| G-P7 | Weighbridge slips are stored as evidence but their date/time is not extracted as a detention timestamp source yet. Small; **after the demo recording** (detention already brackets from gate pass, driver message, POD time) | `orchestrator/workflows.py` `_document` |
| G-P8 | Bill versions rebuilt before sending reuse the number with a `-v2` suffix. Matters only for GST tax invoices (forward charge); RCM bills aren't tax invoices. Kept for the demo. **Question for the CA:** can a revised GST invoice carry a suffix, or must it be a new serial number, or a credit/debit note? | `billing/bill.py` |
