# Models

Every model is one line in `knowledge/sie_models.yaml` (SIE) or `knowledge/agents.yaml` (Claude).
Ids were checked against `superlinked/sie` `packages/sie_server/models/*.yaml` on 6 Dec 2026.
Check each model card for its licence before production use.

| Role | Model | Why | Swap candidates | Known limits |
| --- | --- | --- | --- | --- |
| OCR | `lightonai/LightOnOCR-3-4B` | Printed English/Hindi; 34/34 fields on T20 live (7 Dec) | `zai-org/GLM-OCR` (automatic fallback), `PaddlePaddle/PaddleOCR-VL-1.5` (not in the Serverless catalog since 7 Dec; SIE Local only) | Kannada rendered text came back in the wrong script (smoke, 7 Dec): Kannada OCR is an honest miss |
| Speech | `openai/whisper-large-v3-turbo` | Hindi and Kannada; `language` option per driver | — | Parakeet is European-only; noisy highway audio untested |
| Translate | `google/madlad400-3b-mt` | 400+ languages; English gloss of every draft; inbound to English | — | 512 tokens in / out |
| Extract | `fastino/gliner2-large-v1` | Fields per document type with label check in Python | `fastino/gliner2.5-multi-v1` for Hindi/Kannada text | ~512 tokens per window |
| Decide | `fastino/GLiNER2.5-multi-Decide` | Deduction family/tag, reply class, voice intent, with probabilities | `convaiinnovations/laya-multilingual` (different reply shape) | Thresholds in `sie_models.yaml` |
| Detect | `IDEA-Research/grounding-dino-base` | "rubber stamp" / "handwritten signature" boxes | `google/owlv2-base-patch16-ensemble` (automatic fallback) | Phone-photo accuracy untested |
| Guard | `Qwen/Qwen3Guard-Gen-4B` | Inbound prompt injection, outbound tone | `ibm-granite/granite-guardian-3.0-2b` (different reply shape) | — |
| PII | `superlinked/pii-redact` | Mask before Claude (plus regex for PAN/GSTIN/phone) | `fastino/gliner2-privacy-filter-PII-multi` | Caller masks |
| Agents | `claude-sonnet-5-5` (`knowledge/agents.yaml`) | Four loops with read-only tools and a judged submit | `claude-opus-5-5` for hard cases | Never writes numbers or sends |

## Swap results

Run `make live-read` before and after a one-line change and paste the two scorecards' reading
tables here. Record the date, the knowledge version and both model ids.

| Date | Role | From → to | Field accuracy | SIE seconds | Notes |
| --- | --- | --- | --- | --- | --- |
| | | | | | |
