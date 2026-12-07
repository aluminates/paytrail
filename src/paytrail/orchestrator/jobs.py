"""Idempotent jobs on a Postgres table (SELECT ... FOR UPDATE SKIP LOCKED); retries with
backoff; dead-letter after 5 attempts. With INLINE_JOBS=true (demo, tests) a job runs
immediately in its own session, and its row is still written so it is never run twice."""

from __future__ import annotations

import logging
import traceback
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from paytrail.db.models import Job
from paytrail.db.session import get_engine, new_session
from paytrail.domain import clock
from paytrail.domain.enums import JobStatus
from paytrail.settings import get_settings

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
_depth = 0
_pending: list[tuple[str, dict[str, Any], str | None]] = []


def dispatch(kind: str, payload: dict[str, Any], key: str | None = None, delay: timedelta | None = None) -> int | None:
    """Enqueue (or run inline). Returns the job id, or None when the key already exists or the
    job was deferred. Inline jobs dispatched from inside another job run after that job commits."""
    key = key or f"{kind}:{sorted(payload.items())}"
    if get_settings().inline_jobs and delay is None and _depth > 0:
        _pending.append((kind, payload, key))
        return None
    session = new_session()
    try:
        job = Job(kind=kind, key=key, payload=payload, run_after=clock.now() + (delay or timedelta(0)))
        session.add(job)
        session.commit()
        job_id = job.id
    except IntegrityError:
        session.rollback()
        return None
    finally:
        session.close()
    if get_settings().inline_jobs and delay is None:
        run_job(job_id)
        while _pending and _depth == 0:
            dispatch(*_pending.pop(0))
    return job_id


def claim(batch: int = 1) -> list[int]:
    session = new_session()
    try:
        stmt = (select(Job).where(Job.status == JobStatus.QUEUED, Job.run_after <= clock.now())
                .order_by(Job.id).limit(batch))
        if get_engine().dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        jobs = session.scalars(stmt).all()
        for job in jobs:
            job.status = JobStatus.RUNNING
        session.commit()
        return [j.id for j in jobs]
    finally:
        session.close()


def run_job(job_id: int) -> None:
    global _depth
    from paytrail.orchestrator.workflows import HANDLERS
    from paytrail.read.sie_client import flush_calls

    session = new_session()
    try:
        job = session.get(Job, job_id)
        job.attempts += 1
        job.status = JobStatus.RUNNING
        session.commit()
        kind, payload = job.kind, dict(job.payload)
    finally:
        session.close()
    _depth += 1
    try:
        HANDLERS[kind](**payload)
        status, error = JobStatus.DONE, None
    except Exception as exc:  # recorded; retried by the worker
        log.exception("job %s (%s) failed", job_id, kind)
        status, error = JobStatus.FAILED, "".join(traceback.format_exception_only(exc)).strip()
    finally:
        _depth -= 1
        flush_calls()
    session = new_session()
    try:
        job = session.get(Job, job_id)
        job.error = error
        if status == JobStatus.FAILED:
            if job.attempts >= MAX_ATTEMPTS:
                job.status = JobStatus.DEAD
            else:
                job.status = JobStatus.QUEUED
                job.run_after = clock.now() + timedelta(seconds=2 ** job.attempts * 5)
        else:
            job.status = status
        session.commit()
    finally:
        session.close()
    if status == JobStatus.FAILED and get_settings().inline_jobs:
        raise RuntimeError(f"job {kind} failed: {error}")
