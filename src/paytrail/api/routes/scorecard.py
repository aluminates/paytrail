from __future__ import annotations

import json

from fastapi import APIRouter

from paytrail.db.session import session_scope
from paytrail.observability.run_report import report
from paytrail.settings import get_settings

router = APIRouter(tags=["scorecard"])


@router.get("/scorecard")
def latest_scorecard() -> dict:
    runs = sorted((get_settings().runs_dir).glob("*/scorecard.json"))
    if not runs:
        return {"available": False, "hint": "run: python -m eval.scorecard"}
    return json.loads(runs[-1].read_text())


@router.get("/run-report")
def run_report() -> dict:
    with session_scope() as s:
        return report(s)
