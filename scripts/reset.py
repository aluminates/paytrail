"""Delete the local SQLite database, the media store, the SIE cache and run outputs."""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    for path in (ROOT / "paytrail.db",):
        path.unlink(missing_ok=True)
    for folder in (ROOT / "runs",):
        if folder.exists():
            shutil.rmtree(folder)
    (ROOT / "runs").mkdir(exist_ok=True)
    print("reset: paytrail.db and runs/ cleared")
