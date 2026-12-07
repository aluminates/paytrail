"""WhatsApp-like copies of data/real/voice/*.mp3: mono, 16 kHz, Opus in OGG at 16 kbps.

  python scripts/convert_voice.py        # reached_kn.mp3 -> reached_wa_kn.ogg (existing copies are skipped)

Uses the system ffmpeg if it is on PATH, else the one from imageio-ffmpeg (pip install imageio-ffmpeg).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

VOICE = Path(__file__).resolve().parents[1] / "data" / "real" / "voice"


def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError:
        sys.exit("no ffmpeg on PATH: pip install imageio-ffmpeg")
    return imageio_ffmpeg.get_ffmpeg_exe()


def wa_name(src: Path) -> Path:
    base, _, lang = src.stem.rpartition("_")  # keep the language suffix last: reached_kn -> reached_wa_kn
    return src.with_name(f"{base}_wa_{lang}.ogg")


def main() -> None:
    exe = ffmpeg()
    for src in sorted(VOICE.glob("*.mp3")):
        dst = wa_name(src)
        if dst.exists():
            print(f"skip {dst.name} (exists)")
            continue
        subprocess.run([exe, "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "16000",
                        "-c:a", "libopus", "-b:a", "16k", str(dst)], check=True)
        print(f"{src.name} -> {dst.name} ({dst.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
