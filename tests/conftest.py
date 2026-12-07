"""Every test runs offline (SIE_MODE=mock, LLM_MODE=mock) against a temporary SQLite database,
media store and generated gold set, so it never touches your real data or APIs."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def _reset_caches() -> None:
    from paytrail.channel import provider
    from paytrail.db import session
    from paytrail.knowledge import loader
    from paytrail.read import sie_client
    from paytrail.settings import reset_settings_cache
    from paytrail.storage import media

    reset_settings_cache()
    session.reset_engine()
    sie_client.reset_gateway()
    provider.get_provider.cache_clear()
    media.get_store.cache_clear()
    loader.get_knowledge.cache_clear()


@pytest.fixture(scope="session")
def gold_dir(tmp_path_factory) -> Path:
    from data.generate.build import build
    from data.generate.build_fcm import build as build_fcm

    root = tmp_path_factory.mktemp("data")
    build(root)
    build_fcm(root / "gold_fcm")
    return root


@pytest.fixture()
def env(tmp_path, gold_dir, monkeypatch):
    monkeypatch.setenv("SIE_MODE", "mock")
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("INLINE_JOBS", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("SIE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("DATA_DIR", str(gold_dir))
    for key in ("SIE_API_KEY", "SIE_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    _reset_caches()
    from paytrail.domain import clock

    clock.set_now(None)
    yield {"gold": gold_dir / "gold", "seed": gold_dir / "seed" / "seed.json", "tmp": tmp_path,
           "gold_fcm": gold_dir / "gold_fcm"}
    clock.set_now(None)
    _reset_caches()


@pytest.fixture()
def k():
    from paytrail.knowledge import get_knowledge

    return get_knowledge()


os.environ.setdefault("SIE_MODE", "mock")
os.environ.setdefault("LLM_MODE", "mock")
os.environ["TLS_TRUST"] = "certifi"  # tests never use the local trust store (no network)
