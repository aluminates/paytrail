# POD-to-Payment: project context for Claude Code

Read this first. It covers what the project is, every decision made so far, what the code does
today, and what comes next. As of 7 Dec 2026.

## 1. The project in one paragraph

POD-to-Payment is a WhatsApp-first receivables agent for India's small truck operators (1–10
trucks), built for Superlinked's **Infer-a-thon, Track 1** ("Agentic Businesses in India":
relationship-driven deals, credit terms, WhatsApp/phone follow-ups, multilingual documents,
manual workflows). It does three jobs. It checks the proof of delivery (POD) the moment the driver
sends it (loop 1). It builds a tax-correct freight bill with every line linked to evidence
(loop 2). It contests or accepts each deduction on a short payment, with evidence (loop 3). A
relationship layer sets tone and the escalation ladder. **SIE small models read, Python checks
every number, Claude only drafts where a person must reply, and the owner approves every
outgoing message.**

Persona: **Ramesh**, 4 trucks, Hubballi (Karnataka). Drivers speak Kannada/Hindi. His three
shippers are an FMCG distributor, a cement dealer and a fertiliser company, on 30–60 day terms.

## 2. Hackathon facts

- Build 5–11 Dec 2026; evaluation 12 Dec; top 5 finalists per track 14–15 Dec; finals 20 Dec. Teams of 1–4; prize pool ₹1.5 lakh+.
- Rules: mock APIs and sample data are fine; "build beyond basic LLM wrappers"; use SIE meaningfully; originality matters (close prior art exists: the "Munim" MSME accounts agent repo, so stay transport-specific); it must work.
- Judging weights come with the Track 1 brief (released 5 Dec). **Check the brief against this plan if not done yet.**
- Superlinked's values (from their cookbook): use a fixed workflow where steps can be written down and an agent only where a person replies or the input is novel; every agent is checked by something it can't argue with; one model = one line in YAML; report SIE calls and run time per run, honest misses included.

## 3. Key decisions (do not undo without a reason)

| Decision | Why |
| --- | --- |
| FASTag never brackets detention, only corroborates it | It only sees toll plazas, not the gate. Detention needs ≥2 *independent* timestamps per end: driver voice note/text, gate pass, POD signature time, weighbridge |
| Claude never writes numbers | Drafts use `{{fact:key}}`, `{{rule:id}}`, `{{note:verify}}`; any digit in any script blocks the draft |
| Verdicts come from the verifier | Claude picks among `allowed_verdicts`; Python computes every amount |
| Two-step deduction tagging | SIE Decide picks the *family* from the reason text; the *evidence* picks the exact tag for tds/shortage; a reason naming another LR is always CROSS_LR_ADJUSTMENT |
| Owner approves everything | No send tool exists. Disputes above ₹10,000 need the evidence opened first |
| WhatsApp is the channel; the web dashboard is secondary | Ramesh runs his business from his phone |
| Postgres + object store + job queue + outbox from day 1 | The demo is the product, not a prototype. SQLite works for laptops and tests |
| Mock modes for SIE and Claude | Tests and the scorecard run offline; mock measures logic, live measures reading |
| SIE does all OCR/speech/detection | A hackathon requirement. If a model is weak (e.g. Kannada handwriting), show it as an honest miss |

## 4. Tax and legal facts the system depends on

All of this lives in `knowledge/rules/*.yaml` with an id, section, status
(primary/secondary/background/judgement), dates and sources. **Code never hard-codes these.**

- **TDS (Income-tax Act 2025, in force 1 Apr 2026)**:
  - **Section and rates:** s.393(1) Table Sl.6(i), old 194C. 1% for individual/HUF, 2% for others.
  - **PAN holder type:** the **4th** PAN character (P = individual, H = HUF).
  - **Thresholds:** ₹30,000 for a single payment, ₹1,00,000 aggregate per tax year.
  - **No PAN:** 20% (s.397(2)).
  - **Rounding:** to the nearest ₹10 (s.516); the verifier tolerates ₹10.
  - **Transporter exemption, s.393(4) Table Sl.8:**
    - Owns ≤10 goods carriages at any time in the tax year (a peak test).
    - Gives a declaration with PAN, renewed every tax year and dated before the first payment. No form is prescribed.
    - Without a valid declaration, TDS was correct: accept it and claim the credit.
  - **Forms:** Form 140 (quarterly statement, old 26Q), Form 131 (certificate, old 16A), Form 168/AIS (old 26AS).
  - **Corrections:** allowed within a 2-year window.
  - **TDS on GST:** no TDS on GST shown separately (CBDT Circular 23/2017); this applies to forward-charge bills only.
  - **Who must deduct:** non-audit individual/HUF payers need not deduct.
- **GST on road freight (GTA)**:
  - **Who is a GTA:** anyone who issues an LR. Without an LR, the service is exempt (Entry 18).
  - **Default:** 5% RCM, paid by registered recipients.
  - **Forward charge:** 5% (no ITC), or 18% with ITC from 22 Sep 2025 (12% before). Only with Annexure V, filed 1 Jan–31 Mar.
  - **Unregistered GTA (RCM only):** exempt from registration (Notif. 5/2017-CT); issues the LR plus a plain bill.
  - **Detention:** billed on the same bill as the freight, as a composite supply. This is a *judgement* rule: a departmental view treats it as rental at 18%.
  - **The bill-building order:** no LR → Entry 21 exemption → Annexure V on file → RCM recipient → flag.
- **MSMED Act**:
  - **Payment period (s.15):** ≤45 days from acceptance (15 days with no written agreement). Acceptance = the clean POD date.
  - **Late-payment interest (s.16):** compound, monthly, at 3× the RBI Bank Rate. The Bank Rate is **6.25% (RBI, 4 Dec 2026)**, so the interest rate is 18.75%. Stored as a series in YAML.
  - **Buyer's tax disallowance:** s.37(2)(g) of ITA 2025 (old 43B(h)).
  - **Complaints:** new claims go to the **MSME ODR portal** (since 15 Oct 2025), not Samadhaan.
  - **Who qualifies:** Udyam-registered micro/small enterprises only, registered before the supply.
  - **2026 Amendment Act:** ss.15–16 unchanged; the dispute sections are not yet in force.
- **Carriage by Road Act 2007**:
  - **s.16:** written notice within 180 days of booking is required for loss/damage suits (Essemm Logistics v. Darcl, (2023) 9 SCC 753); a claim bill is not a notice. Use this as leverage, not as a bar.
  - **s.10(2):** liability for delay is capped at the freight.
- **E-way bill**: valid 1 day per 200 km, expiring 23:59 of the last day. Documents must be ≤180 days old; extensions are capped at 360 days. The LR number in Part B is optional.
- **Detention norms** (`contract.detention`): no statute grants it. It's claimable only with agreed terms (rate card, LR terms, WhatsApp acceptance, past precedent); otherwise it's a goodwill request. Market: free time 2–4 h; paid at ₹1,000–1,500/day and often waived.
- **Cement transit-loss tolerance:** 0.2–0.3% (default 0.25%). Fertiliser and FMCG tolerances are learned per shipper.

This system gives no tax or legal advice. A CA should review every non-primary rule before production (`knowledge/gaps.md`).

## 5. Architecture

**Five layers.** Each layer passes forward only what the layer below it can check:

| Layer | Components | Rule |
| --- | --- | --- |
| 1 Intake | WhatsApp gateway (mock / Cloud API), media store (sha256), job queue, trip state machine | Dedupe by message id; store media; never decide |
| 2 Read: SIE small models | OCR (PaddleOCR-VL, LightOnOCR fallback), stamp/signature detection (grounding-dino), Whisper, MADLAD, GLiNER2 extraction, GLiNER2.5 Decide, Qwen3Guard, pii-redact | Cheap, swappable in one YAML line; cached, retried, every call logged |
| 3 Check: Python | Evidence store (append-only), verifier (TDS, GST, MSMED, POD, detention, e-way bill, draft check), bill builder (GST decision tree) | Deterministic; every number comes from `knowledge/` |
| 4 Draft: Claude agents | POD gate, bill packet, deduction investigation, follow-up | Only where a person must reply; read-only tools; judged submit; never sends |
| 5 Approve: the owner | Outbox → owner approval (WhatsApp button or dashboard) → exactly-once send | Nothing is auto-sent |

**Seven loops.** The system is not linear: work repeats through these.

| Loop | Repeats until | Agent |
| --- | --- | --- |
| Driver retake | POD passes, or after 2 retakes the owner calls the consignee | POD gate |
| Shipper reply | Paid, settled, waived or handed to the owner | Deduction, follow-up |
| Follow-up timer | A reply arrives or the escalation ladder ends | Follow-up |
| Owner edit or reject | The owner approves the draft | Any |
| Draft checker | Every number and rule id matches the evidence store (one revision, then review) | Any |
| Human review | The clerk corrects a low-confidence field and the checks rerun | None |
| Agent tool loop | The verifier allows a verdict, within the step limit | All four |

**Triggers:** a WhatsApp message, a clerk upload, or a scheduler timer → trip state machine →
SIE read → verifier → "checks pass?":
- All checks pass: advance state (bill, submit, close) → back to the state machine.
- Low confidence: human review → corrected field → verify again.
- Needs a person or a judgement call: Claude agent loop → draft checker (mismatch → redraft) → owner approval (edit/reject → redraft) → sent → the reply comes back in at the top; no reply by the due date sets a follow-up timer.

**Inside one agent run:**
1. Context goes in: the legal brief, the playbook tag, and the case and shipper with PII masked.
2. Claude calls read-only tools (`get_evidence`, `run_checks`, Decide, `get_playbook`, `get_rule`, ...) within a step limit.
3. Claude calls the submit tool with structured output.
4. The judge checks that the schema is valid, the verdict is allowed and the draft check passes. If not, the problems go back once; after that the run goes to the human review queue.

**Production concerns built in:**
- Idempotency: message id, media sha256, job keys.
- Retries and backoff for SIE cold starts, a fallback model, and a dead-letter queue after 5 attempts.
- Outbox pattern for exactly-once sends.
- `knowledge_version`, prompt version and model ids stored on every decision.
- JSON logs and spans, plus a run report per trip (SIE calls, tokens, seconds, ₹).
- Per-operator row-level security (`db/rls.sql`, still a draft).
- PII masked before Claude and unmasked only in the outbox.
- DPDP Act 2023 consent for driver voice notes. Production with real data uses SIE Local in an Indian region, because Serverless sends inputs to Superlinked.

## 6. Repository layout and what each part does

```text
knowledge/          THE source of truth: rules/*.yaml (53 rules), playbooks/deductions.yaml (34 tags in families),
                    extraction.yaml (fields/labels per doc type), sie_models.yaml (one line per model), agents.yaml
                    (Claude model, limits), context/*.md (legal_brief, glossary, domain, landscape), sources.yaml,
                    gaps.md, validate.py
src/podpay/
  settings.py       env switches: SIE_MODE, LLM_MODE, DATABASE_URL, INLINE_JOBS, WHATSAPP_PROVIDER ...
  channel/          webhook.py (dedupe, media by sha256, link to trip), mock_whatsapp.py, whatsapp_cloud.py
  orchestrator/     jobs.py (Postgres SKIP LOCKED; inline mode defers nested jobs until commit), trip_state.py,
                    workflows.py (all fixed workflows), scheduler.py (follow-up dates, overdue bills), worker.py
  read/             sie_client.py (ONLY SIE caller; Live + Mock backends; cache, retry, fallback, call log),
                    ocr, extract (label-checked cells), stamp, speech, translate, decide, guard, pii, pipeline
  verify/           formats (GSTIN checksum, PAN), documents, pod, detention, eway, weight, tds, gst, msmed,
                    draft_check (placeholder grammar), engine.py (refine() + one handler per tag)
  billing/          gst_tree.py, bill.py, render.py + templates
  deductions/       remittance.py (parser), classify.py, context.py (builds DeductionContext), verdicts.py
  relationship/     profile.py, ladder.py (polite_nudge → statement → dispute_packet → s16 notice → owner/ODR)
  agents/           runtime.py (tool loop, judged submit tool, 1 revision, step limit), llm.py (Anthropic + MockLLM),
                    tools.py (read-only), schemas.py, prompts/*.md, pod_gate.py, deduction.py, packet.py, followup.py
  outbox/           outbox.py (check → guard → English gloss → await approval → exactly-once send), approval.py
  observability/    JSON logs, spans, run_report.py
  api/              FastAPI: /webhook/mock, /webhook/whatsapp, /api/* (trips, bills, deductions, messages, reviews, scorecard)
dashboard/          React + Vite (WhatsApp-style approvals, trips, deductions, reviews, scorecard)
data/generate/      catalog.py (synthetic world + 30 trips), documents.py (renders photos), build.py (+ answer key), load.py
sim/timelapse.py    replays all trips on one clock through the webhook; owner persona approves
eval/scorecard.py   scores every stage against data/gold/*/expected.yaml → runs/<ts>/scorecard.{md,json}
scripts/            smoke_sie.py, smoke_llm.py, seed_db.py, reset.py
tests/              unit, integration, gold regression (63 tests)
```

The design doc with architecture and loop diagrams: https://claude.ai/artifact/X92vmiJyz7qAXEUCVshEFL
(`docs/ARCHITECTURE.md` maps it to the code).

## 7. Data flow (one trip)

1. **Dispatch:** the driver sends an LR photo, then an e-way bill photo. OCR → doc type → fields → cross-match → trip `in_transit`.
2. **Arrival and release:** the "Reached" text, voice notes (Whisper → MADLAD → Decide intent) and gate pass become `trip_event` rows.
3. **POD photo:** OCR + stamp/signature detection, then `verify_pod`.
   - **Pass:** `accepted_on` is set → `build_bill`.
   - **Fail (stamp/signature/LR unreadable):** the POD gate agent drafts a retake request in the driver's language.
   - **LR mismatch or low confidence:** goes to the review queue.
4. **`build_bill`:** detention is computed (bracketed timestamps + contract terms) → GST tree → bill. The bill goes out through a fixed note or, for unusual shippers, the packet agent → outbox → owner approval → bill submitted.
5. **Remittance (photo from the shipper):** parse → for each line: classify → `refine` → `evaluate` → allowed verdicts. An MSMED-late payment adds a receivable line M1. The deduction agent drafts one reply; a case is opened.
6. **Shipper reply:** guard → link to its case (WhatsApp quoted-message id → LR number in the text → last message sent) → Decide reply class → follow-up agent → next ladder step. The scheduler fires follow-ups when no reply comes.

## 8. Current status (end of 6 Dec)

- Draft implementation complete: about 7,900 lines of Python, 163 files. **63 tests pass.** A clean copy was verified to install and run from the README commands alone.
- **Mock scorecard (30 gold trips):**
  - Deductions judged correctly: 17/18 (the miss is planned).
  - Bills correct: 27/27.
  - POD faults caught at delivery: 3/3.
  - Review routing: 7/7.
  - MSMED interest found: 1/1.
  - Follow-ups: 4/4.
  - Money: ₹18,845 recovered (₹9,000 detention claimed + ₹9,845 contested correctly); ₹0 wrongly contested.
  - Safety: 0 unapproved sends; 0 unverifiable numbers.
  - Runtime: about 7 s.
- **Honest miss (designed):** T25. The POD remark is in Kannada ("4 ಚೀಲ ಕಡಿಮೆ" = 4 bags less), and the regex remark classifier doesn't understand it, so the line goes to review instead of accept. Fix: translate non-English remarks with MADLAD before classifying (gap G-P3).
- **Gold faults:**
  - Clean: 10 (one paid at 56 days → MSMED interest).
  - POD missing a stamp → retake: 3.
  - LR mismatch: 2.
  - Detention: 3 claimed, 1 disallowed and contested, 1 with no terms (goodwill).
  - TDS: 2% on an exempt operator ×3; 2% without a valid declaration → partial.
  - Shortage: clean POD → contest; POD remark → accept; cement within tolerance → contest; Kannada remark (the miss).
  - Cross-LR adjustment: 1.
  - Unreadable POD/LR: 2.
- **Synthetic world:** "Ramesh Roadlines" (PAN AHKPR4821L, Udyam micro); shippers Malnad FMCG Distributors Pvt Ltd (kn, 45 days, ₹1,500/day detention), Dharwad Cement Traders (hi, 30 days, per tonne, no detention terms, late declaration), Krishna Agro Fertilisers Ltd (en, 60 days → capped at 45, detention on a scale). All of it is invented; the GSTINs carry valid checksums.

## 9. Not yet verified / open items

- **Live SIE and Claude have never been called with real keys.** The SDK call shapes were checked against `superlinked/sie` and the cookbook (`client.extract(model, Item(images=[png]))` → the `markdown` entity; Whisper with `options={"language": ...}`; Decide via `output_schema={"q": {"type":"choice", ...}}` → `data.q.probabilities`; detection via `labels=` + `options` → `objects`; Qwen3Guard via `chat_completions`; MADLAD via `generate("<2kn> text")`), and the signatures bind offline. Response parsing may still need fixes on the first live run.
- **Kannada OCR:** no SIE OCR model lists Kannada. Run `make smoke-sie` with real photos in `data/real/photos/`.
- **Synthetic voice notes are tones**, so live Whisper gets nothing from them. Detention still brackets via text + gate pass + POD time. Real voice notes go in `data/real/voice/*_kn.ogg|*_hi.ogg`.
- Code gaps (from `knowledge/gaps.md`):
  - G-P2: remittance layouts beyond the SAP-like one.
  - G-P3: translate non-English remarks.
  - G-P4: WhatsApp template messages outside the 24-hour window.
  - G-P5: Alembic migrations and row-level security on child tables.
  - G-P6: Form 168 intake.
- Legal gaps: the Gazette wording of the ITA 2025 sections; no prescribed declaration form; GST on detention unresolved; s.16 interest rate basis (appointed day vs running); the MSMED amendment commencement date.

## 10. How to run

```bash
cp .env.example .env && make install && make data && make test && make scorecard
make dashboard-build && make api            # http://localhost:8000
make smoke-sie                              # needs SIE_API_KEY (or SIE_BASE_URL); cold starts can take minutes
make smoke-llm                              # needs ANTHROPIC_API_KEY
make live-read                              # SIE live, Claude mocked, trips T11 T16 T20 T26
make live-trips                             # both live, trips T11 T16 T20 T24
make live-all                               # both live, all 30
make up                                     # docker: Postgres + MinIO + API + worker
```

## 11. Conventions to keep

- Money is **integer paise** everywhere; format only for display (`domain/money.inr`).
- Rules, rates, thresholds and model ids come from `knowledge/`; run `make validate` after editing it. Every decision row stores `knowledge_version`.
- JSON columns are **reassigned, never mutated in place** (`repositories.append_history`).
- Only `read/sie_client.py` calls SIE; only `outbox/` sends; `verify/` never imports `agents/`.
- New agent behaviour: tools stay read-only; the submit tool's judge returns problems; amounts come from the verifier.
- Inline jobs dispatched inside a job run after it commits (avoids SQLite locks; correct on Postgres too).
- Time comes from `domain/clock` (injectable for the simulator); stored datetimes are aware (IST for display).
- Any change that touches verdicts or amounts: rerun `make scorecard`; the gold regression test pins 17/18 and the other totals.

## 12. Suggested next steps (in order)

1. Read the Track 1 brief and judging criteria; adjust scope if needed.
2. `make smoke-sie` with real bilty/POD photos and Kannada/Hindi voice notes; fix response parsing; record results in `MODELS.md`.
3. `make smoke-llm`, then `make live-trips`; read the blocked drafts and agent logs; tune prompts in `src/podpay/agents/prompts/`.
4. Close G-P3 (MADLAD translation of remarks before classifying) and rerun the scorecard. The T25 honest miss should disappear in live mode; keep it in the story.
5. Demo polish: the 5-minute script (the mess → POD retake in Kannada → bill with detention → short remittance contested with a Hindi/English reply → scorecard + one-line model swap).
6. Business validation, after the hackathon (see §13).

## 13. Business view (from the 6 Dec discussion)

- The pain is real and well documented. No product was found that closes POD → bill → deduction dispute → collection for 1–10 truck operators on WhatsApp.
- **Closest players:** Fleetx (ePOD, WhatsApp payment links, rate and weight checks, but built for ERP-using transporters); BlackBuck and Vahak (own the small-operator relationship, no receivables); HighRadius and iNymbus (deduction disputes for enterprises); US analogues Augment, Denim, TriumphPay and factoring companies.
- **Key risks:**
  - Operators may not contest disputes for fear of losing customers.
  - Small operators have low willingness to pay for software.
  - Customer acquisition cost.
  - Incumbents (BlackBuck) could add this as a feature.
  - Accuracy on handwritten Kannada.
  - Legal claims need a CA's sign-off.
- **Model to test:** a success fee on money recovered as the way in; financing (factoring/TReDS against verified, clean-POD bills) as the venture-scale business. Also consider 10–50 truck transporters who already employ a clerk.
- **Validation before pitching:**
  - Interview 25–30 operators in Hubballi's transport nagar.
  - Run a hands-on pilot with 5–10 operators on real remittances.
  - Measure: ₹ recovered per truck per month, the share of suggested disputes actually sent, and willingness to pay.
  - Talk to one lender or TReDS platform.

## 14. Appendix: handy references

### 14.1 Glossary
| Term | Meaning |
| --- | --- |
| LR / bilty / GR | Lorry Receipt, issued at loading in 3–4 carbon copies. Issuing one makes the operator a GTA |
| POD | Proof of delivery, usually the consignee copy of the LR: stamped, signed and dated, with any remark |
| GTA | Goods Transport Agency (issues a consignment note) |
| RCM / FCM | Reverse charge (the recipient pays GST) / forward charge (the operator charges GST) |
| Detention / free time | Charge for holding the truck beyond the agreed loading/unloading hours |
| Remittance advice | The payer's payment statement, with deductions and reasons |
| Hamali | Loading/unloading labour charges |
| Munshiana | Broker/agent cut |
| Udyam | MSME registration, needed for the MSMED protections |
| ODR | MSME Online Dispute Resolution portal (new delayed-payment claims since 15 Oct 2025) |
| TReDS | Invoice-discounting exchanges (RXIL, M1xchange, Invoicemart) |

### 14.2 SIE call shapes used (verified against superlinked/sie and the cookbook)
```python
from sie_sdk import SIEClient; from sie_sdk.types import Item
client = SIEClient(api_key=..., base_url="https://api.superlinked.com", timeout_s=600)
client.extract("PaddlePaddle/PaddleOCR-VL-1.5", Item(images=[png_bytes]))           # entities[label=="markdown"].text
client.extract("openai/whisper-large-v3-turbo", Item(audio={"data": b, "format": "ogg"}),
               options={"language": "kn", "timestamp_granularities": ["segment"]})  # data.text / data.segments
client.generate("google/madlad400-3b-mt", "<2en> text", max_new_tokens=400, temperature=0)  # .text
client.extract("fastino/gliner2-large-v1", Item(text=t), output_schema={...})       # data.{field}
client.extract("fastino/GLiNER2.5-multi-Decide", Item(text=t),
               output_schema={"q": {"type": "choice", "instructions": q, "criteria": {...}}})  # data.q.probabilities
client.extract("IDEA-Research/grounding-dino-base", Item(images=[png]),
               labels=["rubber stamp", "handwritten signature"], options={"box_threshold": 0.25})  # objects[]
client.chat_completions("Qwen/Qwen3Guard-Gen-4B", [{"role": "user", "content": t}])  # "Safety: Safe|Unsafe"
client.extract("superlinked/pii-redact", Item(text=t), labels=[...])                # entities (start, end, label)
```
- **Local images:** OCR needs `ghcr.io/superlinked/sie-server:latest-cuda12-sglang-vision-extract`; Decide needs `...-cuda12-transformers5`.
- **Parakeet is European-only:** use Whisper for Hindi and Kannada.
- **Data privacy:** Serverless sends inputs to Superlinked, so use only synthetic or consented data.

### 14.3 Draft placeholder grammar (verify/draft_check.py)
- `{{fact:<key>}}`: a value from the evidence store. Kinds: money (paise → ₹), date, pct, hours, ref, text. In the deduction loop, keys are prefixed by line, e.g. `{{fact:D1.contest_amount}}`.
- `{{rule:<rule_id>}}`: renders the rule's citation. A rule with status `background` must be followed by `{{note:verify}}`. A rule with status `judgement` is never allowed.
- Masked PII tokens such as `<PAN_1>` and `<PHONE_2>` are allowed.
- Any other digit, in any script, blocks the draft.

### 14.4 Deduction tags (34) by family
- **tds:** TDS_EXEMPT_DECLARED, TDS_WRONG_RATE, TDS_ON_GST, TDS_BELOW_THRESHOLD, TDS_VALID, TDS_NOT_IN_168
- **gst:** GST_WITHHELD_PENDING_FILING, GST_BILLED_BUT_RCM, GST_RATE_DISPUTE
- **shortage:** SHORTAGE_POD_CLEAN, SHORTAGE_POD_REMARK, SHORTAGE_WITHIN_TOLERANCE, DAMAGE_DEDUCTION, INSURANCE_CLAIM_RECOVERY
- **time:** LATE_DELIVERY_PENALTY, POD_LATE_SUBMISSION, NON_PLACEMENT_PENALTY, EWB_EXPIRY_FINE
- **charges:** DETENTION_DISALLOWED, UNAGREED_CHARGE, HAMALI_UNLOADING, RATE_DIFFERENCE, ADVANCE_ADJUSTMENT, OVERLOAD_PENALTY, GPS_NONCOMPLIANCE_PENALTY, CHALLAN_TOLL_RECOVERY, BROKER_COMMISSION
- **documents:** POD_LOST_ORIGINAL
- **misc:** PAYMENT_CHARGES, SMALL_DIFFERENCE, CROSS_LR_ADJUSTMENT, DUPLICATE_PAYMENT_RECOVERY, UNEXPLAINED
- **receivable:** MSMED_INTEREST_OMITTED (generated by the system, not classified)

Verdicts: contest | accept | partial (contest the excess) | review | follow_up.

### 14.5 Gold trips at a glance (data/gold/trips/Txx/expected.yaml is the answer key)
| Trips | Fault | Expected |
| --- | --- | --- |
| T01–T06, T08–T10 | clean (cement trips carry 1% TDS → TDS_VALID accept) | bill, paid |
| T07 | clean, paid at day 56 on 60-day terms | MSMED_INTEREST_OMITTED review (s.15 caps at 45) |
| T11–T13 | POD missing stamp | retake request, then pass and bill |
| T14–T15 | POD shows the wrong LR | review lr_mismatch, no bill |
| T16, T18 | detention (FMCG, ₹1,500/day) | bill line ₹3,000, paid |
| T17 | detention struck off (fertiliser scale) | DETENTION_DISALLOWED contest ₹3,000; reply → settled |
| T19 | 20 h wait, cement has no terms | review detention_goodwill |
| T20–T22 | 2% TDS on an exempt operator | TDS_EXEMPT_DECLARED contest in full |
| T23 | 2% TDS, cement declaration late | TDS_WRONG_RATE partial (1%) |
| T24 | shortage, clean POD | SHORTAGE_POD_CLEAN contest ₹4,800; shipper asks for the POD → follow-up |
| T25 | Kannada remark "4 bags less" | expected accept; system → review (**honest miss**) |
| T26 | POD remark "3 cartons short" | SHORTAGE_POD_REMARK accept |
| T27 | cement 50 kg short (0.2%) | TDS_VALID accept + SHORTAGE_WITHIN_TOLERANCE contest ₹350 |
| T28 | "Adj against previous bill, LR 4410" | CROSS_LR_ADJUSTMENT review |
| T29 / T30 | unreadable POD / unreadable LR | review low_confidence (T30 still bills) |

Driver phones +919845000101–104 (kn, kn, hi, hi). Shipper contacts +919900000201–203. Owner +910000000001.

### 14.6 Five-minute demo script
1. **The mess (30 s):** a WhatsApp export full of blurry photos, Kannada voice notes and a remittance.
2. **Prevent at delivery (60 s):** T11's POD has no stamp → a Kannada retake request (with its English gloss) → the owner approves → the retake passes.
3. **The bill (60 s):** T16's bill with a ₹3,000 detention line the owner didn't know he could claim; clicking the line shows the gate pass, voice note and POD time. FASTag only corroborates.
4. **Recover (90 s):** time-lapse. T20 short by 2% TDS → the declaration under s.393(4) is attached → the reply cites the rule, with no number typed by Claude. T24 shortage contested with the clean POD; T26 accepted because the POD records it. Show one blocked draft (the checker caught a typed number).
5. **Proof (60 s):** the scorecard, cost per trip (SIE vs Claude), the T25 honest miss and how review caught it, and a one-line model swap.

### 14.7 Troubleshooting
- **SIE first call slow or timing out:** Serverless cold start. `SIE_TIMEOUT_S=600`; results are cached in `runs/.sie_cache/`.
- **"database is locked" (SQLite):** nested writes. Keep `INLINE_JOBS=true` (deferred dispatch) or use Postgres (`make up`).
- **Drafts blocked:** look at `message.problems` (Approvals → blocked) and `agent_run.log`. Usually a typed digit or an unknown fact key.
- **Trip not linked to a message:** the driver isn't in the seed, or no active trip exists. Captions with "LR <no>" always link.
- **Live runs score worse than mock:** that's expected. Read the scorecard's "Reading" table to see whether it's OCR, extraction or the logic.
- **Windows:** use `.venv\Scripts\python` instead of `make`. Fonts fall back if DejaVu is missing.

### 14.8 Ready-made prompts for Claude Code
- "Read CLAUDE.md and knowledge/gaps.md, run `make test` and `make scorecard`, and tell me the state."
- "Run `make smoke-sie`, fix any reply-parsing errors in src/podpay/read/sie_client.py, and keep the mock tests green."
- "Implement G-P3: translate non-English POD remarks with MADLAD before remark_type(); add a test; rerun the scorecard."
- "Add a second remittance layout parser (Tally/Excel export) to deductions/remittance.py, with tests."
- "Run `make live-trips` and summarise blocked drafts and agent tool logs; propose prompt changes."

### 14.9 Key sources (full list in knowledge/sources.yaml)
- RBI MPC resolution, 4 Dec 2026 (Bank Rate 6.25%): rbi.org.in
- GSTN e-way bill advisory, 17 Dec 2024 (the 180/360-day rules): gst.gov.in
- MSME Annual Report 2025-26 (delayed-payment figures)
- Carriage by Road Act 2007 (PRS); Essemm Logistics v. Darcl Logistics, (2023) 9 SCC 753
- ITA 2025 s.393 / s.516 / s.37(2)(g) / s.58: secondary sources (Taxmann, TaxGuru, TDSMAN, Terra Insight). Gazette text not yet read
- SIE: github.com/superlinked/sie, github.com/superlinked/cookbook, superlinked.com/docs
- Redseer on trucking fragmentation; Logistics Insider on detention; Fleetx, HighRadius, Augment (landscape)

### 14.10 Artifacts from the planning chat
- Design doc (problem statement, datasets, architecture and loop diagrams): https://claude.ai/artifact/X92vmiJyz7qAXEUCVshEFL
- Code zip `pod-to-payment.zip` (163 files). The knowledge base was v1 → v2 → v3 inside the zip.
- Original plan: `POD-to-Payment_Infer-a-thon_Track_1_project_plan.md` (1 Dec, @Revanth).
