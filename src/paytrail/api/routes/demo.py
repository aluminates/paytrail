"""Controls for a recorded demo (DEMO_CONTROLS=true only): read or switch the SIE/LLM modes (the demo driver
falls back to mock if a live call fails) and pre-warm the SIE models before the camera rolls."""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from paytrail.settings import get_settings, reset_settings_cache

router = APIRouter(tags=["demo"])


def _enabled() -> None:
    if not get_settings().demo_controls:
        raise HTTPException(404, "demo controls are off (DEMO_CONTROLS=true)")


def _modes() -> dict:
    s = get_settings()
    return {"sie_mode": s.sie_mode, "llm_mode": s.llm_mode, "llm_provider": s.llm_provider,
            "whatsapp_provider": s.whatsapp_provider}


class Modes(BaseModel):
    sie_mode: str | None = None  # mock | live
    llm_mode: str | None = None


@router.get("/demo/mode")
def get_mode() -> dict:
    _enabled()
    return _modes()


@router.post("/demo/mode")
def set_mode(body: Modes) -> dict:
    _enabled()
    from paytrail.read import sie_client

    for key, value in (("SIE_MODE", body.sie_mode), ("LLM_MODE", body.llm_mode)):
        if value is not None:
            if value not in ("mock", "live"):
                raise HTTPException(422, f"{key} must be mock or live")
            os.environ[key] = value
    reset_settings_cache()
    sie_client.reset_gateway()
    return _modes()


@router.post("/demo/prewarm")
def prewarm() -> dict:
    _enabled()
    from paytrail.read.prewarm import prewarm as run
    from paytrail.read.sie_client import flush_calls, get_gateway

    calls = run(get_gateway())
    flush_calls()
    return {**_modes(), "calls": calls}
