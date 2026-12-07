"""Start the judge demo in one process: on an empty database, load the seed and replay every gold trip
(mock SIE + mock LLM unless .env says otherwise), leaving the demo drafts (T11 T16 T20 T35) waiting
for approval; then serve the dashboard and API on port 8000. Used by `docker compose up`.

  python scripts/demo_start.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
os.environ["INLINE_JOBS"] = "true"  # the replay and the owner's clicks run in this process, no worker needed
os.environ.setdefault("SIE_MODE", "mock")
os.environ.setdefault("LLM_MODE", "mock")

HOLD = ["T11", "T16", "T20", "T35"]


def main() -> None:
    import uvicorn
    from sqlalchemy import select

    from paytrail.db.models import Operator
    from paytrail.db.session import init_db, session_scope

    init_db()
    with session_scope() as s:
        seeded = s.scalars(select(Operator)).first() is not None
    if not seeded:
        from data.generate.load import load
        from sim.timelapse import replay

        print(load(ROOT / "data" / "seed" / "seed.json"))
        print(replay(hold=HOLD))
    print("Paytrail demo: http://localhost:8000  (Overview → Needs your attention)")
    uvicorn.run("paytrail.api.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
