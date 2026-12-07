"""Truth sidecar for the real demo voice notes, so mock mode shows their transcript too.

  python scripts/voice_truth.py      # data/real/voice_lines.yaml -> data/real/voice/truth_index.json

Every audio file in data/real/voice/ whose name, without `_wa`, matches a key (reached_hi.mp3, reached_wa_hi.ogg
-> reached_hi) gets an entry: sha256 -> transcript, transcript_en, language. Files without a line are listed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
VOICE = ROOT / "data" / "real" / "voice"
AUDIO = {".ogg", ".mp3", ".wav", ".m4a", ".aac", ".opus"}


def key(path: Path) -> str:
    return path.stem.replace("_wa_", "_")


def build(voice_dir: Path = VOICE, lines_file: Path = ROOT / "data" / "real" / "voice_lines.yaml") -> dict:
    lines = yaml.safe_load(lines_file.read_text(encoding="utf-8")) or {}
    truth, missing = {}, []
    for f in sorted(p for p in voice_dir.glob("*") if p.suffix.lower() in AUDIO and p.stat().st_size):
        line = lines.get(key(f))
        if line is None:
            missing.append(f.name)
            continue
        truth[hashlib.sha256(f.read_bytes()).hexdigest()] = {
            "file": f"real/voice/{f.name}", "transcript": line["transcript"], "transcript_en": line["transcript_en"],
            "language": line["language"]}
    if voice_dir.exists():
        (voice_dir / "truth_index.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"files": len(truth), "no_line": missing}


if __name__ == "__main__":
    print(build())
