"""Spans: OpenTelemetry when installed and configured, otherwise a timed log line."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

log = logging.getLogger("trace")

try:  # pragma: no cover - optional
    from opentelemetry import trace as _otel

    _tracer = _otel.get_tracer("paytrail")
except Exception:  # pragma: no cover
    _tracer = None


@contextmanager
def span(name: str, **attrs) -> Iterator[None]:
    started = time.perf_counter()
    if _tracer is not None:
        with _tracer.start_as_current_span(name, attributes={k: str(v) for k, v in attrs.items()}):
            yield
    else:
        yield
    log.debug("span %s", name, extra={"span": name, "ms": round((time.perf_counter() - started) * 1000, 1), **attrs})
