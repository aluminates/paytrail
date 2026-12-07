# data/real — your own test material (never committed)

Synthetic data cannot tell you how SIE reads a crumpled carbon-copy bilty or a driver's voice
note from a noisy highway. Put a few real or hand-made samples here before a live reading-quality run:

- `photos/` — phone photos of LRs and PODs: blank LR books from a stationery shop filled in by
  hand, with Kannada and Hindi remarks; crumpled, angled, low light. WhatsApp them to yourself
  first so they get WhatsApp's compression.
- `voice/` — 10–30 s voice notes, named `<anything>_kn.ogg` (Kannada) or `<anything>_hi.ogg`
  (Hindi). The suffix sets Whisper's language.

`make smoke-sie` reads everything here. To score them, add a `truth_index.json` in this folder
in the same shape as `data/gold/truth_index.json` (sha256 → {"ocr_text": ..., "stamp": true} or
{"transcript": ..., "transcript_en": ..., "language": "kn"}).

Only use material you have the right to use, with consent from anyone whose voice or details
appear in it (DPDP Act 2023).
