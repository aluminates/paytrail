# knowledge/ — the system's legal, tax and domain context

Everything the POD-to-Payment pipeline and agents know about Indian tax, law and
transport documents lives here. Code never hard-codes a rate, threshold or section
number: it reads them from `rules/*.yaml`. Claude never states a rule from memory:
it is given the relevant `context/*.md` brief and cites rule ids, and the draft
checker rejects any rule id, section or number it cannot find here.

## Layout

| Path | Read by | Purpose |
| --- | --- | --- |
| `sources.yaml` | validator, humans | Every source, with type (primary/secondary/background) and URL |
| `rules/tds.yaml` | `verify.py`, deduction agent tools | TDS under the Income-tax Act 2025 (old 194C), transporter exemption, forms, remedies |
| `rules/gst_gta.yaml` | `bill.py`, `verify.py` | GST on road freight: GTA definition, RCM/forward charge, rates, exemptions, invoice text |
| `rules/msmed.yaml` | follow-up agent, `verify.py` | MSMED 45-day rule, s.16 interest, Samadhaan, s.37(2)(g) leverage |
| `rules/documents.yaml` | `read.py`, `verify.py` | LR, POD, e-way bill, GSTIN/PAN formats, checksum, validity |
| `rules/carriage.yaml` | deduction agent | Carriage by Road Act 2007: shortage/damage liability, delay cap, s.16 notice |
| `playbooks/deductions.yaml` | deduction agent, `verify.py`, scorecard | **The deduction taxonomy**: one tag per deduction type, signals, evidence, checks, verdict logic, legal basis, reply points |
| `context/legal_brief.md`, `glossary.md` | Claude (system prompt context) | Short readable briefs that reference rule ids |
| `context/domain.md` | data generator, agents, team | How the money and documents actually flow (Track C) |
| `context/landscape.md` | team, pitch | Similar systems and the lessons adopted (Track D) |
| `sie_models.yaml` | `read/sie_client.py` | SIE model ids per role (one-line swap), call options, reading thresholds |
| `extraction.yaml` | `read/` | Fields and labels per document type, doc-type keywords, voice-intent and reply classes |
| `agents.yaml` | `agents/` | Claude model id, step limit, revisions, review limits |
| `gaps.md` | team | Open items still to verify |
| `validate.py` | CI / day-1 check | Loads every YAML, checks source ids resolve, runs GSTIN/PAN self-tests |

## Tagging conventions

Every rule has:

- `id`: dotted, stable (`tds.exemption.transporter`). Agents cite these ids, not prose.
- `section`: the current statutory reference; `old_section` where it was renumbered.
- `status`: one of
  - `primary`: checked against an official text (Gazette, CBIC, incometaxindia, indiacode)
  - `secondary`: consistent across two or more professional sources, not yet read in the official text
  - `background`: from general knowledge; **verify before the demo cites it**
  - `judgement`: no authority settles it; the system flags it for the owner instead of asserting it
- `effective_from` (and `effective_to` where superseded).
- `sources`: ids from `sources.yaml`.

Agent rule: a draft may *assert* `primary` and `secondary` rules, may cite `background`
rules only with "subject to verification", and must route `judgement` items to the owner.

This is not tax or legal advice. The owner decides what is sent.
