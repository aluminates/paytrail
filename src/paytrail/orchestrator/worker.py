"""Worker process: python -m paytrail.orchestrator.worker (set INLINE_JOBS=false for the API)."""

from __future__ import annotations

import logging
import time

from paytrail.db import init_db
from paytrail.observability.logging import setup_logging
from paytrail.orchestrator.jobs import claim, run_job
from paytrail.orchestrator.scheduler import tick


def main(poll_seconds: float = 1.0, tick_every: float = 60.0) -> None:  # pragma: no cover - long-running
    setup_logging()
    init_db()
    log = logging.getLogger("worker")
    last_tick = 0.0
    log.info("worker started")
    while True:
        for job_id in claim(batch=5):
            try:
                run_job(job_id)
            except Exception:
                log.exception("job %s crashed", job_id)
        if time.time() - last_tick > tick_every:
            tick()
            last_tick = time.time()
        time.sleep(poll_seconds)


if __name__ == "__main__":
    main()
