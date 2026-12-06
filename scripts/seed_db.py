"""Reset the database and load data/seed/seed.json (generate it first with `make data`)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from data.generate.load import load  # noqa: E402

if __name__ == "__main__":
    print(load(ROOT / "data" / "seed" / "seed.json"))
