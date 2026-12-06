"""FastAPI app: webhooks (mock + WhatsApp Cloud), dashboard API, approvals, scorecard.

Run: uvicorn podpay.api.main:app --reload
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from podpay.api.routes import approvals, bills, deductions, evidence, scorecard, trips, webhook
from podpay.db import init_db
from podpay.observability.logging import setup_logging
from podpay.settings import ROOT


def create_app() -> FastAPI:
    setup_logging()
    init_db()
    app = FastAPI(title="POD-to-Payment", version="0.1.0")
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])
    app.include_router(webhook.router)
    for module in (trips, bills, deductions, approvals, evidence, scorecard):
        app.include_router(module.router, prefix="/api")

    @app.get("/healthz")
    def health() -> dict:
        return {"ok": True}

    dist = Path(ROOT) / "dashboard" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
    return app


app = create_app()
