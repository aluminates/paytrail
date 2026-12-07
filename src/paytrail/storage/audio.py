"""Browser-playable copies of voice notes. WhatsApp sends Opus in OGG, which not every browser plays
(older Safari); an MP3 copy plays everywhere. Uses the system ffmpeg, else imageio-ffmpeg (`.[audio]`)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

PLAYABLE = {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave"}


def ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError:
        return None
    return imageio_ffmpeg.get_ffmpeg_exe()


def mp3_copy(data: bytes, sha: str, cache_dir: Path) -> bytes | None:
    """An MP3 of the audio (cached by sha); None when no ffmpeg is available or conversion fails."""
    out = cache_dir / f"{sha}.mp3"
    if out.exists():
        return out.read_bytes()
    exe = ffmpeg()
    if exe is None:
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    src = cache_dir / f"{sha}.src"
    src.write_bytes(data)
    try:
        subprocess.run([exe, "-loglevel", "error", "-y", "-i", str(src), "-ac", "1", "-b:a", "64k", str(out)],
                       check=True, timeout=60)
    except (subprocess.SubprocessError, OSError):
        return None
    finally:
        src.unlink(missing_ok=True)
    return out.read_bytes()
