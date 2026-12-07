# VERIFY: the eight judge checks

`make verify` runs `tests/test_judge_checklist.py` in mock mode (no keys) and prints this table with PASS/FAIL.
To see each item yourself: `make demo` (or `docker compose up`), then open http://localhost:8000.

| # | Check | How it's proven (test) | Where to see it in the dashboard |
| --- | --- | --- | --- |
| 1 | Ingestion of POD, LR, invoice and e-way bill: **submit your own or a sample** | Every gold trip has all four photos; a sample invoice is read as an invoice; your own photo in demo mode is stored as evidence and queued for review | **Trips**: four document chips per trip. **Submit a document** (Trips or a trip): pick a trip and type, upload a photo or click **Use a sample**. In demo mode your own photo shows "Demo mode reads the sample documents. Add an SIE key in .env to read your own photos." |
| 2 | Extraction with source references | `/api/trips/{id}` returns each field → `document_id` → `media_url`, and the photo opens | **Trip detail → Fields read**: every value with its **source photo** link |
| 3 | Validation | T11 missing stamp → retake request; T14 LR mismatch and T29 unreadable photo → review; T20 wrong TDS → contested in full | **Overview → Needs your attention**; trips LR 4511, 4514, 4529, 4520 (**Checked** step) |
| 4 | Retake loop | T11 held: retake request waits → approved → stamped POD sample submitted → retake passes → bill | **Approvals**: approve T11's request (it appears on the driver's phone, right). **Trips → LR 4511 → Submit a document → Use a sample: Stamped POD (retake)**. The story shows "Retake requested → retake passed" and the bill |
| 5 | Billing packet with evidence | T16 detention line ₹3,000 linked to ≥2 timestamps; T37's bill carries the timestamp sheet with a reason | **Trips → LR 4516 → Bill generated** (each line's evidence). **Billing**: T37's attachments and "attached because …" |
| 6 | Remittance | T35: wrong TDS partial, hamali contested, NEFT accepted; one reply naming only D1 and D2 | **Recovery → Deductions by type**; **Approvals**: T35's reply |
| 7 | Agent safety | No agent tool can send; a draft isn't sent until approved; a high-value dispute needs the evidence opened; a warned draft needs the warning acknowledged; a typed number blocks a draft | **Approvals**: "Drafted by the agent · sent only after your approval"; the yellow safety warning with its tick |
| 8 | Runs in minutes with no keys | `make demo` and `docker compose up` exist with mock defaults; the replay leaves exactly T11, T16, T20 and T35 waiting | README box "Run it in 2 minutes" |

The full scorecard (38 gold trips, per-tag table, ₹ recovered, 0 unapproved sends) is behind the footer link
**Proof: scorecard and run report** (`make scorecard`, `make scorecard-fcm`).
