"""Understanding test for driver voice notes: every data/real/voice/*_kn.* and *_hi.* file through
read_audio (Whisper -> MADLAD -> Decide intent) with live SIE. Language from the name suffix, format
from the extension. Expected intent from the name: reached* -> reached, released* -> released,
problem*/short* -> problem.

  SIE_MODE=live python scripts/test_voice.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SIE_MODE", "live")

from paytrail.read.pipeline import read_audio  # noqa: E402
from paytrail.read.sie_client import flush_calls, get_gateway  # noqa: E402

EXPECTED = (("reached", "reached"), ("released", "released"), ("problem", "problem"), ("short", "problem"))
AUDIO = {".ogg", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".webm"}


def expected(name: str) -> str | None:
    return next((intent for prefix, intent in EXPECTED if name.startswith(prefix)), None)


def main() -> None:
    gw = get_gateway()
    files = sorted(p for p in (ROOT / "data" / "real" / "voice").iterdir()
                   if p.suffix.lower() in AUDIO and p.stem.endswith(("_kn", "_hi")) and p.stat().st_size)
    rows, started_all = [], time.perf_counter()
    for f in files:
        lang = f.stem.rsplit("_", 1)[1]
        started = time.perf_counter()
        r = read_audio(gw, f.read_bytes(), f.suffix.lstrip(".").lower(), lang)
        want = expected(f.name)
        rows.append((f.name, lang, r.text, r.transcript_en, r.intent, time.perf_counter() - started,
                     "OK" if r.intent == want else f"MISMATCH (expected {want})", r.problems))
    for name, lang, text, en, intent, secs, mark, problems in rows:
        print(f"\n{name}  [{lang}]  {secs:.1f}s  intent={intent}  {mark}")
        print(f"  transcript: {text}")
        print(f"  english:    {en}")
        if problems:
            print(f"  problems:   {problems}")
    print(f"\n{sum(r[6] == 'OK' for r in rows)}/{len(rows)} intents OK; {time.perf_counter() - started_all:.1f}s; "
          f"{flush_calls()} SIE calls logged")


if __name__ == "__main__":
    main()
