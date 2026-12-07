# Paytrail

> **Run it in 2 minutes** (no keys)
> ```bash
> make demo           # Python 3.12+, uv and Node 18+ → http://localhost:8000
> docker compose up    # or, with only Docker → http://localhost:8000
> ```

A WhatsApp-first receivables agent for India's small truck operators (Infer-a-thon Track 1).
It reads POD photos, voice notes and trip documents with **SIE small models**, checks every
number in **Python against a tax and legal knowledge base**, uses an agent model only where a
driver or shipper has to reply, and sends **nothing without the owner's approval**.

- Loop 1, at delivery: a POD without a stamp or signature gets a retake request in the driver's language.
- Loop 2, at billing: a tax-correct freight bill (GST decision tree, detention bracketed by two independent timestamps), with every line linked to evidence.
- Loop 3, after payment: every deduction is tagged (34 playbook tags), checked, and contested or accepted, with a reply that cites only verified facts and rules.

Status: **demo v1**. In mock mode the 38-trip gold set scores 25/25 deductions and 35/35 bills correct with
0 unapproved sends; the one miss is the documented honest miss (T38, a faint stamp). The live path (SIE +
an OpenAI model on Azure) has run end to end on single trips. `make verify` proves the eight judge checks
(see [VERIFY.md](VERIFY.md)). Recording the demo live: [DEMO.md](DEMO.md) (`make demo-stage`, `make demo-drive`).

---

## 1. Run it offline in five minutes (no keys needed)

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 18+ (dashboard only).

```bash
cp .env.example .env          # defaults: SIE_MODE=mock, LLM_MODE=mock, SQLite
make install                  # venv + dependencies
make data                     # renders 38 gold trips (+ a Form 168 upload) and the 5-trip forward-charge set
make test                     # 89 tests: knowledge, verifier, agents, outbox, API, both gold sets
make scorecard                # replays all 38 trips through the webhook and scores them (always mock mode)
make scorecard-fcm            # the forward-charge operator (Basava Logistics, 5 trips)
```

`make scorecard` prints a table and writes `runs/<timestamp>/scorecard.md`. In mock mode, SIE
answers from ground-truth sidecars and Claude is a scripted agent, so this measures the
**logic**: verifier, deduction engine, loops, draft checker and outbox. Live mode measures the
**reading** and **Claude** too.

Look at the running app:

```bash
make dashboard-build && make api     # http://localhost:8000: approvals, trips, deductions, reviews, scorecard
```

The database already holds the last scorecard run. To start fresh and watch drafts wait for
approval: `python -m sim.timelapse --no-approve`, then approve them on the Approvals tab.

## 2. Connect SIE

1. Get a key at console.superlinked.com and put it in `.env`:
   ```
   SIE_API_KEY=sk-sie-...
   ```
   For SIE Local, set `SIE_BASE_URL=http://localhost:8080` instead. OCR needs the
   `cuda12-sglang-vision-extract` image and Decide needs `cuda12-transformers5`; see SIE's README.
2. Optional but strongly advised: put a few real phone photos of bilties and PODs in
   `data/real/photos/`, and Kannada and Hindi voice notes in `data/real/voice/` named `*_kn.ogg` or `*_hi.ogg`.
3. Run the day-1 smoke test, with one real call per role:
   ```bash
   make smoke-sie
   ```
   It checks OCR, extraction, stamp detection (stamped and unstamped POD), Decide, MADLAD
   (en→kn, en→hi, kn→en), guard (normal and injection), PII, and Whisper on your voice notes.
   It also renders Kannada text for OCR if a Kannada font is installed. **The first calls can
   take minutes while Serverless models cold-start.** Results are saved in `runs/smoke_sie-*.json`.
4. Measure reading quality with SIE live and Claude mocked, on 4 trips:
   ```bash
   make live-read
   ```
   The scorecard's "Reading" table shows field accuracy per document and script. "Stamp
   detection" shows true and false positives. Thresholds live in `knowledge/sie_models.yaml`.

To swap a model, change one line in `knowledge/sie_models.yaml`, rerun `make live-read`, and
record the result in `MODELS.md`.

## 3. Connect Claude

Through the Anthropic API:
```
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...
```
Or through Azure AI Foundry (deploy a Claude model in the Foundry portal first):
```
LLM_PROVIDER=foundry
ANTHROPIC_FOUNDRY_RESOURCE=my-resource      # or ANTHROPIC_FOUNDRY_BASE_URL=https://my-resource.services.ai.azure.com/anthropic
ANTHROPIC_FOUNDRY_API_KEY=...               # leave empty to use Entra ID: pip install -e ".[azure]" and `az login`
CLAUDE_DEPLOYMENT=claude-sonnet-5-5         # the deployment name, if it differs from the model id
```
Or an OpenAI model deployed in Azure AI Foundry / Azure OpenAI (Chat Completions with function calling;
the agent loops, judges and draft checks are the same):
```
LLM_PROVIDER=azure_openai
AZURE_OPENAI_BASE_URL=https://my-resource.openai.azure.com/openai/v1/   # or https://my-resource.services.ai.azure.com/openai/v1/
AZURE_OPENAI_API_KEY=...                                                # leave empty to use Entra ID (".[azure]" extra)
AZURE_OPENAI_DEPLOYMENT=gpt-6-luna                                      # the deployment name
```
```bash
make smoke-llm ARGS=--check   # validate the configuration only, no network
make smoke-llm                # prints provider, resource and deployment, then one tool call with tokens used
make live-one-azure           # trip T20 end to end with the OpenAI model (SIE mocked)
```
A 404 means the base URL doesn't end in `/openai/v1/` or the deployment name is wrong; a 401 means
the key or Entra ID login is wrong.

**First Azure OpenAI run (gpt-6-luna, the default live setup):** set `LLM_PROVIDER=azure_openai` and the
`AZURE_OPENAI_*` lines, then `make smoke-llm ARGS=--check` → `make smoke-llm` → `make live-one` (T20, SIE mocked)
→ `make live-trips`.
The provider uses the Responses API with `reasoning_effort: low` (`knowledge/agents.yaml` → `providers.azure_openai`).
To change the effort edit that one line (`none | minimal | low | medium | high`) and rerun `make smoke-llm`, which prints
the api, effort and reasoning tokens. `api: chat` also works, but on gpt-6-luna only with `reasoning_effort: none`
(Chat Completions refuses function tools with reasoning).

**First Foundry run (Claude):**
1. In `.env`: `LLM_PROVIDER=foundry`, `ANTHROPIC_FOUNDRY_RESOURCE` (name only) or `ANTHROPIC_FOUNDRY_BASE_URL=https://<resource>.services.ai.azure.com/anthropic`, the key (or `az login`), and `CLAUDE_DEPLOYMENT=<your deployment name>`.
2. `make smoke-llm ARGS=--check`: no network; prints exactly what is missing.
3. `make smoke-llm`: one tool call. 401 = wrong key, 403 = wrong resource or no access, 404 = deployment name not found (`model` is the deployment name); request ids are printed.
4. `make live-one`: trip T20 with Claude live and SIE mocked; read `runs/<ts>/scorecard.md` and the agent log.
5. `make live-trips`: four trips with SIE and Claude live.
The model id and limits (`max_steps`, `max_revisions`) are in `knowledge/agents.yaml`. The
default is `claude-sonnet-5-5`; `CLAUDE_DEPLOYMENT` overrides it. Errors log the Foundry
`request-id` / `apim-request-id` headers for support tickets.

## 3a. MSMED interest (owner-triggered)

A micro or small Udyam-registered operator must be paid within 45 days of acceptance (15 without a
written agreement); after that, s.16 interest runs at 3x the RBI Bank Rate with monthly rests. A
late remittance adds an `M1` line. On the Deductions page, **Claim interest** on that line (or
`POST /api/bills/{id}/claim-interest`, `POST /api/cases/{id}/claim-interest`) drafts an s.16
notice with the interest statement attached (principal, due date, days late, Bank Rate on the
appointed day, interest). An owner's click skips the ₹500 minimum of the automatic suggestion,
but the notice still waits for approval. Drafts never mention ODR.

## 3b. A forward-charge operator (second gold set)

Ramesh bills under reverse charge (no GST on his bills). `data/gold_fcm` is a second, separate
world: **Basava Logistics**, GST-registered, forward charge at 18% (Annexure V filed for 2026-27),
with a Karnataka and a Maharashtra shipper. Its tax invoices carry SAC 9965, the place of supply,
both GSTINs and the Annexure III declaration; GST is split CGST + SGST within Karnataka and IGST to
Maharashtra. If the Annexure V date or year is missing or outside the 1 Jan–31 Mar window, the bill
falls back to reverse charge and the owner is told.

```bash
make scorecard-fcm      # 6 trips: intra-state, inter-state, TDS on GST, GST withheld before/after GSTR-1, unregistered buyer loaded in Goa
```
The clerk ticks "reported in GSTR-1" on a forward-charge bill (Trips page) so a payer's
"GST withheld pending GSTR-1" deduction is contested instead of followed up.

## 4. Live test runs

| Command | SIE | Claude | Trips | What it shows |
| --- | --- | --- | --- | --- |
| `make live-read` | live | mock | T11 T16 T20 T26 | Reading quality only |
| `make live-trips` | live | live | T11 T16 T20 T24 | POD retake, detention, TDS contest, shortage contest and a follow-up, end to end |
| `make live-all` | live | live | all 38 | The demo scorecard |

What to check after a live run:
- `runs/<ts>/scorecard.md`: summary, misses (with the check that would catch them), and cost and latency.
- In the dashboard, Approvals → *blocked*: drafts the draft checker or guard stopped. In live
  mode this shows where Claude typed a number or cited an unverified rule. Each run also stores
  its tool log in `agent_run.log`.
- Rerun the same command: SIE results are cached by input hash in `runs/.sie_cache/`, so a
  rerun costs only the Claude calls.

Note: the gold voice notes are synthetic tones, so live Whisper returns nothing for them.
Detention is still bracketed by the driver's "Reached" text, the gate pass and the POD time.
Use `data/real/voice/` for real speech tests.

## 5. Send your own WhatsApp messages (mock channel)

```bash
make seed && make api
curl -X POST localhost:8000/webhook/mock -H 'content-type: application/json' \
  -d '{"id":"m1","from":"+919845000101","type":"text","text":"Reached LR 4501","ts":"2026-10-01T22:30:00+05:30"}'
# a photo: "type":"image", "media_b64": "<base64>", "mime":"image/jpeg", "text":"POD LR 4501"
```
The clerk can upload a remittance PDF or photo with `POST /api/uploads` (multipart `file`), and
Form 168 the same way (CSV or text export, or a photo/PDF for OCR; layout in `deductions/form168.py`).
It is reconciled per payer and quarter; a shortfall after the Form 140 due date becomes a
`TDS_NOT_IN_168` follow-up draft. The result shows on the Deductions page.
The owner approves from the dashboard, or with WhatsApp buttons (`approve:<id>`) once the
Cloud API is connected (`WHATSAPP_PROVIDER=cloud`; see `channel/whatsapp_cloud.py`).

## 6. Production-shaped stack (Docker)

```bash
make up           # Postgres + MinIO + API (serves the dashboard) + worker, INLINE_JOBS=false
docker compose exec api python scripts/seed_db.py
docker compose exec api python -m sim.timelapse --no-reset
```

## 7. Troubleshooting: "self-signed certificate in certificate chain"

A corporate proxy or antivirus (Netskope, Zscaler, Avast, ...) intercepts HTTPS and re-signs it with its
own root, which the OS trusts but Python's certifi bundle doesn't. TLS verification is never switched off;
you only choose which roots to trust:

```bash
make check-tls    # per host (SIE, your LLM endpoint): the issuer Python sees, certifi / system / bundle, a one-line fix
```
- `intercepted by <issuer>: set TLS_TRUST=system`: add `TLS_TRUST=system` to `.env` (uses the OS trust store via `truststore`).
- Not trusted by the OS store either: export the proxy's root CA as a `.pem` (ask IT, or Keychain Access → export),
  then `TLS_TRUST=bundle` and `TLS_CA_BUNDLE=/path/to/root.pem` (certifi plus that root).
- `TLS_TRUST` applies to SIE (`read/sie_client.py`, an httpx client with the same base URL and redirects off) and to
  the Azure OpenAI / Anthropic / Foundry clients (`agents/llm.py`); see `src/paytrail/tls.py`.

## Layout

```text
knowledge/        tax and legal rules (YAML), deduction playbook, extraction schemas, model ids, agent settings, briefs
src/paytrail/
  channel/        webhook, mock WhatsApp, WhatsApp Cloud API              (layer 1)
  orchestrator/   jobs (SKIP LOCKED), trip state machine, workflows, scheduler, worker
  read/           sie_client (the only SIE caller), ocr, extract, stamp, speech, translate, decide, guard, pii  (layer 2)
  verify/         formats, documents, pod, detention, eway, weight, tds, gst, msmed, draft_check, engine (34 tags)  (layer 3)
  billing/        GST decision tree (FCM/RCM, CGST+SGST/IGST), bill assembly, HTML/PDF, interest statement, timestamp sheet
  deductions/     remittance parser, classify, context, verdicts, form168 (upload + TDS reconciliation)
  relationship/   shipper profile, escalation ladder, tailoring (bill_packet.yaml rules)
  agents/         runtime (tool loop + judged submit), tools, schemas, prompts, 4 loops   (layer 4)
  outbox/         drafts → checks → owner approval → exactly-once send     (layer 5)
  observability/  JSON logs, spans, run report (SIE calls, tokens, ₹)
  api/            FastAPI: webhooks, dashboard API, approvals, scorecard
dashboard/        React (Vite) owner workspace: Overview, Trips + trip story, Billing, Recovery, Approvals with a mock WhatsApp phone
data/generate/    synthetic worlds (Ramesh: 38 trips + Form 168; Basava FCM: 5 trips) with independent answer keys
sim/              time-lapse replay through the webhook, owner persona
eval/             scorecard
scripts/          smoke_sie, smoke_llm, seed_db, reset
tests/            unit, integration, gold regression
```

`docs/ARCHITECTURE.md` maps the design doc to this code.

## Guardrails Claude can't argue with

1. **No numbers from Claude.** Drafts use `{{fact:key}}` and `{{rule:id}}`. Any digit in any
   script blocks the draft (`verify/draft_check.py`).
2. **Verdicts come from the verifier.** Claude picks among `allowed_verdicts`; amounts are computed in `verify/engine.py`.
3. **Law only from `knowledge/`.** A background rule needs `{{note:verify}}`. A judgement rule never goes into a draft.
4. **No send tool.** The outbox sends only approved rows. Disputes above ₹10,000 need the evidence opened first.
5. **PII is masked before Claude** (regex plus pii-redact) and unmasked only in the outbox.
6. **Bounded runs.** A step limit and one revision; a failed run goes to the human review queue.
7. **Guard on both sides.** Inbound shipper text and outbound drafts both pass Qwen3Guard. Outbound drafts are judged in
   context (the situation, then the draft); Unsafe blocks, Controversial waits with a yellow warning the owner must tick
   before Approve is enabled (`knowledge/agents.yaml` → `guard`).

## Changing a rule

Edit `knowledge/rules/*.yaml` or `knowledge/playbooks/deductions.yaml`, then run `make validate test`.
Every decision row stores the `knowledge_version` hash. Open items are in `knowledge/gaps.md`;
a CA should review every rule whose status is `secondary`, `background` or `judgement` before
production. This system gives no tax or legal advice: the owner decides.

## Draft: known gaps and TODO

- The live LLM (an OpenAI model on Azure, `LLM_PROVIDER=azure_openai`, gpt-6-luna, Responses API) passes `make smoke-llm` and `make live-one`; live SIE is not yet run (call shapes match the SDK and the cookbook). Claude on Azure AI Foundry is wired but not called.
- The remittance parser knows one SAP-like layout. Real payers vary, so unknown layouts go to the clerk.
- Kannada handwriting OCR is unverified: no SIE OCR model lists Kannada. Kannada POD remarks are translated by MADLAD before they are classified; live quality is unmeasured.
- The honest miss (T38): a faint, smudged stamp the detector scores below the threshold gets a needless retake request.
- Late evidence (a gate pass after the bill draft) refreshes an unsent bill; a changed detention rebuilds it as `<no>-v2`. Weighbridge timestamps are not yet extracted (G-P7).
- Place of supply follows IGST s.12(8) (`gst.place_of_supply.transport`, status secondary): a CA should check it before real forward-charge bills (gap G-B19).
- WhatsApp Cloud API: template messages for sends outside the 24-hour window are still to do.
- Alembic migrations and row-level security on child tables are still to do (`src/paytrail/db/README.md`).
- The bill PDF needs WeasyPrint (`pip install -e ".[pdf]"`); HTML works without it.
