# Paytrail - POD to Payment

**Paytrail is a WhatsApp-first receivables assistant for India's small truck operators.**

It checks proof-of-delivery documents at delivery, creates evidence-backed freight bills, and helps operators understand and contest deductions in remittance payments. The system combines Superlinked SIE models for document and language tasks with deterministic tax, GST, MSMED, and deduction verification. Agent-generated drafts are never sent without owner approval.

Built for the Infer-a-thon Track 1.

## What it does

| Workflow | What happens |
| --- | --- |
| POD check | A missing stamp or signature triggers a retake request in the driver's language. |
| Freight billing | The system calculates GST, detention, and TDS; bill lines link to their source documents and timestamps. |
| Deduction recovery | Remittance deductions are classified and checked against evidence and a 34-tag playbook. |
| Operator approval | The dashboard prepares drafts for review. Nothing leaves the outbox without an explicit owner action. |
| Human review | Unreadable documents, low-confidence fields, and unresolved deductions are routed for review rather than guessed. |

## Demo

Requirements: Python 3.12+, `uv`, and Node 18+.

```bash
make demo
```

This runs entirely with mock models and opens:

**http://localhost:8000**

No API key is required. The demo seeds 38 synthetic trips, keeps representative drafts waiting for approval, and provides a React dashboard for Overview, Trips, Billing, Recovery, and Approvals.

Docker-only setup:

```bash
docker compose up
```

The Docker setup also exposes the API and dashboard at **http://localhost:8000**.

## Superlinked SIE models

Paytrail keeps SIE model IDs in `knowledge/sie_models.yaml`. `src/paytrail/read/sie_client.py` is the only module that calls SIE. It provides live and offline backends, retries live calls, caches responses by input hash, records latency and cost-related metadata, and falls back to compatible models where configured.

| Model | Role | How Paytrail uses it | What it does |
| --- | --- | --- | --- |
| `lightonai/LightOnOCR-3-4B` | Active OCR | Reads LR copies, POD photos, invoices, e-way bills, gate passes, weighbridge slips, and scanned uploads. | Converts images and PDF pages into searchable Markdown/text. SIE output is flattened into labelled text lines before field extraction. |
| `zai-org/GLM-OCR` | OCR fallback | Used automatically after the primary OCR model fails. | Provides OCR through the same text-output interface. Indic coverage is unverified. |
| `PaddlePaddle/PaddleOCR-VL-1.5` | OCR alternative | Configured for SIE Local; not an automatic Serverless choice. | OCR alternative with broad language coverage, including Devanagari. It does not support Kannada. |
| `openai/whisper-large-v3-turbo` | Speech | Transcribes Hindi/Kannada driver voice notes with the driver's language hint. | Produces timestamped transcript data for detention milestones such as arrival and release. |
| `google/madlad400-3b-mt` | Translation | Converts Hindi/Kannada voice text or POD remarks to English and produces an English gloss for operator drafts. | 400+ language multilingual translation using the `<2xx>` target-language prefix. |
| `fastino/gliner2-large-v1` | Active extraction | Reads fields from OCR text for POD, LR, invoice, e-way bill, remittance, gate-pass, and weighbridge document types. | Extracts structured field spans from a document window. Python validates that each value is on a labelled source line. |
| `fastino/gliner2.5-multi-v1` | Extraction alternative | Configured as a role candidate, not currently selected as the active extraction role. | Multilingual field extraction for Hindi/Kannada document text. |
| `knowledgator/gliner-relex-large-v1.0` | Configured relation model | Listed in model configuration for relationship extraction, but not wired into the current reading pipeline. | Intended for entity and relation extraction. |
| `fastino/GLiNER2.5-Decide` | Active classification | Classifies deduction reasons, shipper replies, voice intents, and, as a fallback, document types. | Returns probabilities for a controlled set of categories. Paytrail requires a top-score threshold and minimum category margin. |
| `convaiinnovations/laya-multilingual` | Decide alternative | Configured as a candidate, not currently selected in the active Decide role. | Multilingual classification alternative. |
| `IDEA-Research/grounding-dino-base` | Active detection | Finds rubber stamps and handwritten signatures in POD photos. | Produces bounding boxes and confidence scores for configured labels. |
| `google/owlv2-base-patch16-ensemble` | Detection fallback | Used automatically after the primary detector fails. | Open-vocabulary object detection alternative for stamp/signature labels. |
| `Qwen/Qwen3Guard-Gen-4B` | Active safety guard | Checks inbound shipper text and outbound operator drafts in context. | Returns Safe, Unsafe, or Controversial plus categories. |
| `ibm-granite/granite-guardian-3.0-2b` | Guard alternative | Configured for future model swapping; not selected by the active fallback list. | Safety classification alternative with a compatible guard review pattern. |
| `superlinked/pii-redact` | PII detection | Finds person, phone, PAN, GSTIN, bank-account, and address spans before text reaches the LLM. | Returns entity spans that Paytrail replaces with reversible placeholders. |

The active roles are OCR, speech, translation, extraction, Decide, detection, guard, and PII. `ocr_fallback` and `detect_alt` are automatic fallbacks because they share the same result shape. The remaining alternatives can be selected by changing one role line in `knowledge/sie_models.yaml`.

### How SIE fits in the pipeline

```text
WhatsApp/photo/audio
        |
        v
SIE reading layer
OCR / transcription / translation / extraction / classification / detection / guard / PII
        |
        v
Deterministic verifier
GST, TDS, detention, document, MSMED, and deduction checks
        |
        v
LLM drafting, with read-only tools
        |
        v
Draft checker + safety guard
        |
        v
Owner approval + exactly-once outbox
```

SIE reads evidence. It does not calculate deductions or decide whether payment should be sent.

## LLM setup

The reading and verifier architecture also supports a separate LLM for drafting. Supported providers are Anthropic, Claude through Azure AI Foundry, and Azure OpenAI.

| Provider | Configuration | Default |
| --- | --- | --- |
| Anthropic | `LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY` | Claude configured in `knowledge/agents.yaml` |
| Azure AI Foundry | `LLM_PROVIDER=foundry`, Foundry resource or base URL, key or Entra ID | Claude deployment |
| Azure OpenAI | `LLM_PROVIDER=azure_openai`, base URL, API key or Entra ID | Configurable deployment such as `gpt-6-luna` |

Copy the environment template and start in offline mode:

```bash
cp .env.example .env
make install
```

`make smoke-llm ARGS=--check` validates provider configuration without network calls. `make smoke-llm` makes one test tool call.

For SIE Live mode:

```bash
SIE_API_KEY=sk-sie-...
SIE_MODE=live
```

Or use SIE Local:

```bash
SIE_BASE_URL=http://localhost:8080
SIE_MODE=live
```

OCR and detection/decide roles use SIE's vision/runtime configurations. Run the full SIE check with:

```bash
make smoke-sie
```

Real sample files can be placed in `data/real/photos/` and `data/real/voice/`.

## Run and evaluation commands

| Command | Mode | Purpose |
| --- | --- | --- |
| `make demo` | Mock | Start the interactive dashboard with seeded data |
| `make verify` | Mock | Run the eight judge checklist checks |
| `make test` | Mock | Run knowledge validation and the test suite |
| `make scorecard` | Mock | Replay 38 synthetic trips and score deduction/bill correctness |
| `make scorecard-fcm` | Mock | Test forward-charge GST scenarios for 6 Basava Logistics trips |
| `make live-read` | SIE live, LLM mock | Measure document reading quality on T11, T16, T20, and T26 |
| `make live-trips` | SIE and LLM live | Run end-to-end checks on T11, T16, T20, and T24 |
| `make live-all` | SIE and LLM live | Run all 38 trips |

Run results are written under `runs/`. Live SIE responses are cached by input hash in `runs/.sie_cache/`.

## Current demo evidence

The repository includes a synthetic gold set for reproducible offline evaluation:

- 38 reverse-charge/RCM-style trips in `data/gold/`
- 6 forward-charge GST trips in `data/gold_fcm/`
- Scorecards generated by `make scorecard` and `make scorecard-fcm`
- Judge evidence for the eight checklist items in `VERIFY.md`

The offline scorecard is a system-logic test: SIE and LLM outputs are replaced by deterministic fixtures, so it validates verifiers, workflows, evidence handling, draft checks, and the outbox. Live runs test the reading and drafting layers in addition to that logic.

## Safety and control

1. **Numbers come from verification code, not the agent.** Draft templates use fact and rule placeholders.
2. **Deduction verdicts are constrained.** The agent selects only verdicts allowed by the deterministic verifier.
3. **Rules come from versioned knowledge files.** Unknown rule IDs, unsupported numbers, and judgment rules are blocked.
4. **No agent has a send tool.** The outbox sends only after owner approval.
5. **PII is masked before drafting.** Original values are restored only in the approval/outbox stage.
6. **Runs are bounded.** Step limits and one revision reduce the chance of an agent loop continuing indefinitely.
7. **Inbound and outbound text is guarded.** Unsafe content is blocked. Controversial outbound drafts require owner acknowledgement.
8. **Low confidence is human-readable.** Missing fields, unreadable documents, conflicting evidence, and uncertain classifications remain review items.

## Glossary

| Term | Full form or meaning |
| --- | --- |
| AIS | Annual Information Statement. An income-tax statement that includes certain tax and financial transaction information. |
| Annexure III | GST declaration used on some forward-charge GTA tax invoices to state the taxpayer's and recipient's GST details and place of supply. |
| Annexure V | GTA forward-charge declaration for the relevant financial year. |
| API | Application Programming Interface. The HTTP interface used by the dashboard and integrations. |
| CGST | Central Goods and Services Tax. |
| Consignee | The person or business receiving the goods. |
| Consignor | The person or business sending the goods. |
| Decide | SIE's classification/extraction capability for controlled-choice questions; Paytrail uses it with probability thresholds. |
| Detention | A charge for holding a vehicle beyond the agreed loading or unloading free time. |
| EWB | E-way Bill. A GST document authorizing the movement of goods that meets applicable value and route rules. |
| FCM | Forward Charge Mechanism. The GTA operator charges GST on the freight bill and pays the GST. |
| FCM Annexure V | The declaration operators use to opt into forward charge for GTA services for a specified period. |
| FCM invoice | A tax invoice issued under forward charge, including applicable GST and invoice/GST declarations. |
| Free time | The contracted period allowed for loading or unloading before detention starts. |
| Freight bill | The operator's charge document for transporting goods, including freight and eligible additional lines. |
| GLiNER | Generalist and Lightweight Named Entity Recognition. An extraction model family used to identify document fields and PII spans. |
| Gold set | A synthetic set of trips and answer keys used for repeatable offline evaluation. |
| GST | Goods and Services Tax. |
| GSTIN | Goods and Services Tax Identification Number. |
| GSTR-1 | GST outward-supply return filed by a supplier reporting issued invoices and sales. |
| GSTR-2B | GST inward-supply statement used by the recipient to check eligible input tax credit. |
| GTA | Goods Transport Agency. A road transporter that issues a consignment note and provides GTA services. |
| Hamali | Loading or unloading labour charge. |
| IGST | Integrated Goods and Services Tax. Applied to inter-state supplies. |
| Infer-a-thon | The hackathon track for which this project was submitted. |
| LLM | Large Language Model. Paytrail uses it for bounded drafting, while verifiers decide amounts and legal outcomes. |
| LR / Lorry Receipt / bilty / GR | Lorry Receipt or consignment note issued at loading. It identifies the consignor, consignee, goods, route, vehicle, and freight. |
| MADLAD | A many-language translation model used by Paytrail to translate Hindi/Kannada text to English and produce language glosses. |
| MSME | Micro, Small and Medium Enterprise. |
| MSMED Act | Micro, Small and Medium Enterprises Development Act, 2006. It includes payment deadlines and statutory interest provisions for qualifying suppliers. |
| MSEFC / Samadhaan | MSME Facilitation Council / MSME delayed-payment case and facilitation portal. |
| NEFT | National Electronic Funds Transfer. A bank remittance mechanism. |
| ODR | Online Dispute Resolution. Paytrail drafts do not use or promise this process. |
| OCR | Optical Character Recognition. Converts photos and scanned pages into text. |
| PAN | Permanent Account Number. An Indian tax identifier. |
| PII | Personally Identifiable Information, such as phone numbers, PAN, GSTIN, account numbers, names, and addresses. |
| POD | Proof of Delivery. The consignee's delivery acknowledgement, usually on or with the LR, showing receipt and any shortage/damage remarks. |
| RCM | Reverse Charge Mechanism. The freight recipient pays or accounts for applicable GST instead of the GTA operator charging it. |
| SAC | Services Accounting Code. Paytrail uses SAC 9965 for GTA freight services. |
| SGST | State Goods and Services Tax. |
| SIE | Superlinked Inference Engine. The model execution platform used for OCR, speech, translation, extraction, classification, detection, guard, and PII tasks. |
| TDS | Tax Deducted at Source. Tax withheld from payment and credited against the payee's tax account. |
| TDS certificate / Form 131 | A certificate for TDS deducted and deposited, historically issued as Form 16A. |
| TDS quarterly statement / Form 140 | The payer's TDS statement, historically reported in Form 26Q for resident payments. |
| TDS annual statement / Form 168 | The deductee's annual tax statement, historically displayed in Form 26AS. |
| Udyam | MSME registration system and registration record used to establish MSME eligibility. |
| UTR | Unique Transaction Reference. The bank reference identifying a NEFT or other electronic remittance. |
| WhatsApp Cloud API | Meta's hosted WhatsApp Business messaging interface. |

## Architecture

| Layer | Responsibility | Location |
| --- | --- | --- |
| Intake | WhatsApp webhook/mock/channel, jobs, trip state machine | `src/paytrail/channel/`, `src/paytrail/orchestrator/` |
| Read | SIE gateway, OCR, extraction, speech, translation, detection, guard, PII | `src/paytrail/read/` |
| Verify | Documents, POD, detention, GST, TDS, e-way, weight, deduction and MSMED checks | `src/paytrail/verify/`, `src/paytrail/deductions/`, `src/paytrail/billing/` |
| Agent | Tool loop, prompts, schemas, and response judging | `src/paytrail/agents/` |
| Relationship | Shipper profile and escalation/tailoring | `src/paytrail/relationship/` |
| Outbox | Draft verification, approval, PII restoration, exactly-once send | `src/paytrail/outbox/` |
| API/dashboard | FastAPI services and operator workspace | `src/paytrail/api/`, `dashboard/` |
| Evaluation | Gold data, replay, scorecards, judge checks | `data/`, `eval/`, `tests/`, `scripts/` |

See `docs/ARCHITECTURE.md` for the design map and `VERIFY.md` for the judge checklist.

## Production-shaped deployment

```bash
make up
docker compose exec api python scripts/seed_db.py
docker compose exec api python -m sim.timelapse --no-reset
```

The Docker stack includes PostgreSQL, MinIO, the API/dashboard, and a worker.

## Knowledge and maintenance

Tax and legal rules live under `knowledge/`:

- `knowledge/rules/` contains GST, TDS, MSMED, documents, and carriage rules.
- `knowledge/playbooks/deductions.yaml` contains the deduction taxonomy and allowed verdict logic.
- `knowledge/sie_models.yaml` contains SIE model IDs and thresholds.
- `knowledge/agents.yaml` contains agent model and run settings.
- `knowledge/gaps.md` tracks open legal and data questions.

Validate the knowledge base and run tests after rule changes:

```bash
make validate
make test
```

## Limitations

Paytrail is an operator-assistance and hackathon demo, not production tax or legal advice. Kannada handwriting, faint POD stamps, noisy speech, unknown remittance layouts, and real-world document variation require human review or more calibration.

The current limitations and remaining pilot work are tracked in `TODO.md`. Open legal and compliance questions are tracked in `knowledge/gaps.md`.

## Repository layout

```text
src/paytrail/       Python application
dashboard/          React/Vite operator dashboard
knowledge/          Versioned rules, playbooks, and model configuration
data/               Synthetic worlds and generated gold sets
eval/               Scorecard and evaluation tooling
sim/                Timelapse replay tooling
scripts/            Setup, smoke, seed, and reset commands
tests/              Unit and integration tests
runs/               Generated reports and live SIE cache
```
