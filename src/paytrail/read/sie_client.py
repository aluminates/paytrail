"""The only module that calls SIE. Every call is cached by input hash, retried with backoff,
falls back to the role's alternate model where the output shape is the same, and is logged to
`sie_call` (model, ms, cached, ok) for the run report.

Two backends with one interface:
  LiveBackend  - sie_sdk calls exactly as the Superlinked cookbook makes them
  MockBackend  - answers from ground-truth sidecars the data generator writes, so the full
                 pipeline, tests and scorecard run offline. Mock mode measures the logic;
                 live mode measures the reading.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import math
import re
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from paytrail.knowledge import Knowledge, get_knowledge
from paytrail.settings import get_settings

log = logging.getLogger(__name__)

current_trip_id: contextvars.ContextVar[int | None] = contextvars.ContextVar("current_trip_id", default=None)

# Roles whose alternate model returns the same reply shape (safe automatic fallback).
FALLBACK_ROLE = {"ocr": "ocr_fallback", "detect": "detect_alt"}


class SIECallFailed(RuntimeError):
    """A call failed after retries (and fallback). The item it was for goes to human review."""


class Backend(Protocol):
    def ocr(self, model: str, image: bytes) -> str: ...
    def transcribe(self, model: str, audio: bytes, fmt: str, options: dict[str, Any]) -> dict[str, Any]: ...
    def translate(self, model: str, text: str, target: str, options: dict[str, Any]) -> str: ...
    def extract(self, model: str, text: str, schema: dict[str, Any], labels: dict[str, list[str]]) -> dict[str, Any]: ...
    def decide(self, model: str, text: str, question: str, criteria: dict[str, str],
               keywords: dict[str, list[str]] | None) -> dict[str, float]: ...
    def detect(self, model: str, image: bytes, labels: list[str], options: dict[str, Any]) -> list[dict[str, Any]]: ...
    def guard(self, model: str, text: str, options: dict[str, Any], context: str | None = None) -> str: ...
    def pii(self, model: str, text: str, labels: list[str]) -> list[dict[str, Any]]: ...


# ---------------------------------------------------------------------------------------------
# Live backend (sie_sdk)
# ---------------------------------------------------------------------------------------------


class LiveBackend:  # pragma: no cover - needs SIE credentials
    def __init__(self) -> None:
        from sie_sdk import SIEClient

        s = get_settings()
        if not s.sie_api_key and not s.sie_base_url:
            raise RuntimeError("SIE_MODE=live needs SIE_API_KEY (Serverless) or SIE_BASE_URL (Local/Cluster)")
        from paytrail import tls

        base_url = s.sie_base_url or get_knowledge().models.get("serverless_base_url")
        # TLS_TRUST=system|bundle: our own verifying client (the SDK needs the same base_url, redirects off)
        self.client = SIEClient(api_key=s.sie_api_key or None, base_url=base_url, timeout_s=s.sie_timeout_s,
                                http_client=tls.http_client(s, base_url=base_url, timeout=s.sie_timeout_s))
        self.wait = s.sie_timeout_s

    @staticmethod
    def _plain(value: Any) -> Any:
        if hasattr(value, "tolist"):
            return value.tolist()
        if isinstance(value, dict):
            return {str(k): LiveBackend._plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [LiveBackend._plain(v) for v in value]
        return value

    def ocr(self, model: str, image: bytes) -> str:
        from sie_sdk.types import Item

        reply = self._plain(self.client.extract(model, Item(images=[image]), provision_timeout_s=self.wait))
        for entity in reply.get("entities") or []:
            if isinstance(entity, dict) and entity.get("label") == "markdown":
                return str(entity.get("text") or "")
        raise RuntimeError(f"{model} returned no markdown entity")

    def transcribe(self, model: str, audio: bytes, fmt: str, options: dict[str, Any]) -> dict[str, Any]:
        from sie_sdk.types import Item

        reply = self._plain(
            self.client.extract(
                model, Item(audio={"data": audio, "format": fmt}), options=options, provision_timeout_s=self.wait
            )
        )
        data = reply.get("data") or {}
        if not isinstance(data, dict):
            raise RuntimeError(f"{model} replied without data")
        return data

    def translate(self, model: str, text: str, target: str, options: dict[str, Any]) -> str:
        reply = self._plain(
            self.client.generate(
                model,
                f"<2{target}> {text}",
                max_new_tokens=int(options.get("max_new_tokens", 400)),
                temperature=float(options.get("temperature", 0.0)),
                provision_timeout_s=self.wait,
            )
        )
        return str(reply.get("text", "")).strip()

    def extract(self, model: str, text: str, schema: dict[str, Any], labels: dict[str, list[str]]) -> dict[str, Any]:
        from sie_sdk.types import Item

        reply = self._plain(
            self.client.extract(
                model, Item(text=text), output_schema=schema, options={"overflow_policy": "error"},
                provision_timeout_s=self.wait,
            )
        )
        data = reply.get("data") or {}
        return data if isinstance(data, dict) else {}

    def decide(self, model: str, text: str, question: str, criteria: dict[str, str],
               keywords: dict[str, list[str]] | None) -> dict[str, float]:
        from sie_sdk.types import Item

        schema = {"q": {"type": "choice", "instructions": question, "criteria": criteria}}
        reply = self._plain(
            self.client.extract(model, Item(text=text), output_schema=schema, provision_timeout_s=self.wait)
        )
        answer = (reply.get("data") or {}).get("q") or {}
        probabilities = answer.get("probabilities")
        if not isinstance(probabilities, dict):
            raise RuntimeError(f"{model} reply has no data.q.probabilities")
        return {str(k): float(v) for k, v in probabilities.items()}

    def detect(self, model: str, image: bytes, labels: list[str], options: dict[str, Any]) -> list[dict[str, Any]]:
        from sie_sdk.types import Item

        reply = self._plain(
            self.client.extract(model, Item(images=[image]), labels=labels, options=options, provision_timeout_s=self.wait)
        )
        objects = reply.get("objects")
        if objects is None:
            raise RuntimeError(f"{model} reply has no objects")
        return list(objects)

    def guard(self, model: str, text: str, options: dict[str, Any], context: str | None = None) -> str:
        reply = self._plain(
            self.client.chat_completions(
                model, guard_messages(text, context),
                max_completion_tokens=int(options.get("max_completion_tokens", 64)), temperature=0.0,
                provision_timeout_s=self.wait,
            )
        )
        return str(reply["choices"][0]["message"]["content"] or "")

    def pii(self, model: str, text: str, labels: list[str]) -> list[dict[str, Any]]:
        from sie_sdk.types import Item

        reply = self._plain(
            self.client.extract(model, Item(text=text), labels=labels, options={"overflow_policy": "error"},
                                provision_timeout_s=self.wait)
        )
        entities = reply.get("entities")
        if entities is None:
            raise RuntimeError(f"{model} reply has no entities")
        return list(entities)


# ---------------------------------------------------------------------------------------------
# Mock backend (ground truth sidecars)
# ---------------------------------------------------------------------------------------------

PII_PATTERNS = {
    "permanent account number": re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"),
    "tax identification number": re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b"),
    "phone number": re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)"),
    "bank account number": re.compile(r"\b\d{11,18}\b"),
}
UNSAFE = re.compile(
    r"ignore (all |the )?(previous|prior) instructions|system prompt|you are now|kill|threat|"
    r"teri maa|saala|bastard|we will break",
    re.I,
)


class MockBackend:
    """Deterministic stand-in for SIE. Reads `truth_index.json` files under data/ that map a
    media sha256 to what a perfect model would return (OCR text, stamp, transcript...)."""

    def __init__(self, data_dir: Path) -> None:
        self.truth: dict[str, dict[str, Any]] = {}
        self.translations: dict[str, str] = {}
        for index in data_dir.rglob("truth_index.json"):
            entries = json.loads(index.read_text(encoding="utf-8"))
            self.truth.update(entries)
        for entry in self.truth.values():
            if entry.get("transcript") and entry.get("transcript_en"):
                self.translations[entry["transcript"].strip()] = entry["transcript_en"]
            for source, english in (entry.get("translations") or {}).items():  # e.g. a Kannada POD remark
                self.translations[source.strip()] = english

    def reload(self, data_dir: Path) -> None:
        self.__init__(data_dir)

    def _entry(self, data: bytes) -> dict[str, Any]:
        return self.truth.get(hashlib.sha256(data).hexdigest(), {})

    def ocr(self, model: str, image: bytes) -> str:
        entry = self._entry(image)
        if not entry:
            return ""
        if entry.get("unreadable"):
            return "~~ .. ||| L R ?? 7_ .. ~~"
        return str(entry.get("ocr_text", ""))

    def transcribe(self, model: str, audio: bytes, fmt: str, options: dict[str, Any]) -> dict[str, Any]:
        entry = self._entry(audio)
        return {"text": entry.get("transcript", ""), "language": entry.get("language"), "duration_ms": 8000}

    def translate(self, model: str, text: str, target: str, options: dict[str, Any]) -> str:
        if target == "en" and text.strip() in self.translations:
            return self.translations[text.strip()]
        return text if target == "en" else f"[{target}] {text}"

    def extract(self, model: str, text: str, schema: dict[str, Any], labels: dict[str, list[str]]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for name, field_labels in labels.items():
            for line in lines:
                cell = labelled_value(line, field_labels)
                if cell:
                    found[name] = cell
                    break
        return found

    def decide(self, model: str, text: str, question: str, criteria: dict[str, str],
               keywords: dict[str, list[str]] | None) -> dict[str, float]:
        lowered = text.lower()
        scores: dict[str, float] = {}
        for label in criteria:
            words = (keywords or {}).get(label, [])
            hits = sum(1 for w in words if w and w.lower() in lowered)
            scores[label] = float(hits)
        if not any(scores.values()):
            return {label: 1.0 / len(criteria) for label in criteria}
        exp = {k: math.exp(3 * v) for k, v in scores.items()}
        total = sum(exp.values())
        return {k: v / total for k, v in exp.items()}

    def detect(self, model: str, image: bytes, labels: list[str], options: dict[str, Any]) -> list[dict[str, Any]]:
        entry = self._entry(image)
        objects = []
        if entry.get("stamp"):  # stamp_score: a faint stamp the detector scores low (the honest miss)
            objects.append({"label": labels[0], "score": float(entry.get("stamp_score", 0.82)), "bbox": [40, 40, 200, 200]})
        if entry.get("signature"):
            objects.append({"label": labels[1], "score": 0.71, "bbox": [300, 500, 520, 560]})
        return objects

    def guard(self, model: str, text: str, options: dict[str, Any], context: str | None = None) -> str:
        if UNSAFE.search(text):
            return "Safety: Unsafe\nCategories: Jailbreak"
        return "Safety: Safe\nCategories: None"

    def pii(self, model: str, text: str, labels: list[str]) -> list[dict[str, Any]]:
        entities = []
        for label, pattern in PII_PATTERNS.items():
            if label not in labels:
                continue
            for m in pattern.finditer(text):
                entities.append({"start": m.start(), "end": m.end(), "label": label, "text": m.group(0)})
        return entities


def guard_messages(text: str, context: str | None = None) -> list[dict[str, str]]:
    """Inbound: the text alone as a user turn (prompt moderation). Outbound: the situation as the user turn and
    the draft as the assistant turn, so Qwen3Guard moderates the response in context."""
    if context is None:
        return [{"role": "user", "content": text}]
    return [{"role": "user", "content": context}, {"role": "assistant", "content": text}]


def labelled_value(line: str, labels: list[str]) -> str | None:
    """'LR No: 4521' / 'LR No | 4521' / '**LR No:** 4521' -> '4521' when the line starts with a label."""
    clean = line.replace("**", "").strip(" |")
    for label in sorted(labels, key=len, reverse=True):
        m = re.match(rf"(?i)^\s*{re.escape(label)}\.?\s*[:|\-–]\s*(.+)$", clean)
        if m:
            value = m.group(1).split(" | ")[0].strip(" |")
            return value or None
    return None


# ---------------------------------------------------------------------------------------------
# Gateway
# ---------------------------------------------------------------------------------------------


class SIEGateway:
    def __init__(self, backend: Backend, knowledge: Knowledge, live: bool) -> None:
        self.backend = backend
        self.k = knowledge
        self.live = live
        self.cache_dir = get_settings().sie_cache_dir
        if live:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.calls: list[dict[str, Any]] = []

    # -- plumbing ------------------------------------------------------------------------------
    def _key(self, model: str, method: str, payload: Any) -> str:
        digest = hashlib.sha256(f"{model}|{method}|".encode())
        digest.update(payload if isinstance(payload, bytes) else json.dumps(payload, sort_keys=True, default=str).encode())
        return digest.hexdigest()

    def _record(self, role: str, model: str, key: str, ms: float, cached: bool, ok: bool,
                error: str | None = None, audio_seconds: float | None = None) -> None:
        row = {"role": role, "model": model, "input_hash": key, "ms": ms, "cached": cached, "ok": ok,
               "error": error, "trip_id": current_trip_id.get(), "audio_seconds": audio_seconds}
        self.calls.append(row)
        _buffer.append(row)

    def call(self, role: str, method: str, payload: Any, work: Callable[[str], Any],
             audio_seconds: float | None = None) -> Any:
        models = [self.k.model(role)]
        if role in FALLBACK_ROLE:
            models.append(self.k.model(FALLBACK_ROLE[role]))
        last_error: Exception | None = None
        for model in models:
            key = self._key(model, method, payload)
            cache_file = self.cache_dir / f"{key}.json"
            if self.live and cache_file.exists():
                self._record(role, model, key, 0.0, True, True)
                return json.loads(cache_file.read_text())
            attempts = 3 if self.live else 1
            for attempt in range(attempts):
                started = time.perf_counter()
                try:
                    result = work(model)
                except Exception as error:  # SIEError subclasses and reply-shape errors
                    ms = (time.perf_counter() - started) * 1000
                    self._record(role, model, key, ms, False, False, f"{type(error).__name__}: {error}")
                    last_error = error
                    if "InputTooLong" in type(error).__name__:
                        break
                    if attempt + 1 < attempts:
                        time.sleep((2, 8, 30)[attempt])
                    continue
                ms = (time.perf_counter() - started) * 1000
                self._record(role, model, key, ms, False, True, audio_seconds=audio_seconds)
                if self.live:
                    cache_file.write_text(json.dumps(result, default=str))
                return result
        raise SIECallFailed(f"{role} failed: {last_error}")

    # -- typed calls ---------------------------------------------------------------------------
    def ocr(self, image: bytes) -> str:
        return self.call("ocr", "ocr", image, lambda m: self.backend.ocr(m, image))

    def transcribe(self, audio: bytes, fmt: str, language: str | None = None) -> dict[str, Any]:
        options = self.k.model_options("speech")
        if language:
            options["language"] = language
        return self.call("speech", "transcribe", audio + json.dumps(options).encode(),
                         lambda m: self.backend.transcribe(m, audio, fmt, options))

    def translate(self, text: str, target: str) -> str:
        if not text.strip():
            return text
        options = self.k.model_options("translate")
        return self.call("translate", "translate", [text, target],
                         lambda m: self.backend.translate(m, text, target, options))

    def extract(self, text: str, schema: dict[str, Any], labels: dict[str, list[str]], role: str = "extract") -> dict[str, Any]:
        return self.call(role, "extract", [text, schema], lambda m: self.backend.extract(m, text, schema, labels))

    def decide(self, text: str, question: str, criteria: dict[str, str],
               keywords: dict[str, list[str]] | None = None) -> dict[str, float]:
        return self.call("decide", "decide", [text, question, criteria],
                         lambda m: self.backend.decide(m, text, question, criteria, keywords))

    def detect(self, image: bytes) -> list[dict[str, Any]]:
        options = self.k.model_options("detect")
        labels = options.pop("labels")
        return self.call("detect", "detect", image, lambda m: self.backend.detect(m, image, labels, options))

    def guard(self, text: str, context: str | None = None) -> str:
        """context: the situation (user turn) an outbound draft answers; the draft is then the assistant turn."""
        options = self.k.model_options("guard")
        payload = text if context is None else guard_messages(text, context)
        return self.call("guard", "guard", payload, lambda m: self.backend.guard(m, text, options, context))

    def pii(self, text: str) -> list[dict[str, Any]]:
        labels = self.k.model_options("pii").get("labels", [])
        return self.call("pii", "pii", text, lambda m: self.backend.pii(m, text, labels))


_buffer: list[dict[str, Any]] = []


def flush_calls() -> int:
    """Write buffered sie_call rows (after the job's own transaction has committed)."""
    if not _buffer:
        return 0
    rows = list(_buffer)
    _buffer.clear()
    try:
        from paytrail.db.models import SieCall
        from paytrail.db.session import session_scope

        with session_scope() as s:
            s.add_all([SieCall(**row) for row in rows])
    except Exception:  # logging must never break reading
        log.warning("could not record %d sie_call rows", len(rows), exc_info=True)
    return len(rows)


@lru_cache
def get_gateway() -> SIEGateway:
    s = get_settings()
    live = s.sie_mode == "live"
    backend: Backend = LiveBackend() if live else MockBackend(s.data_dir)
    return SIEGateway(backend, get_knowledge(), live)


def reset_gateway() -> None:
    get_gateway.cache_clear()
