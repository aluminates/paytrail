from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse

from paytrail.channel.mock_whatsapp import parse_mock_payload
from paytrail.channel.provider import Inbound, get_provider
from paytrail.channel.webhook import ingest
from paytrail.domain import clock
from paytrail.settings import get_settings

router = APIRouter(tags=["webhook"])


@router.post("/webhook/mock")
def mock_webhook(payload: dict) -> dict:  # sync: processing (live SIE can take seconds) runs off the event loop
    """Mock WhatsApp: {"id","from","type","text","media_b64","mime","filename","button","ts"} or {"messages":[...]}"""
    return {"accepted": ingest(parse_mock_payload(payload))}


@router.get("/webhook/whatsapp")
async def verify(request: Request) -> PlainTextResponse:
    params = request.query_params
    if params.get("hub.verify_token") != get_settings().whatsapp_verify_token:
        raise HTTPException(403)
    return PlainTextResponse(params.get("hub.challenge", ""))


@router.post("/webhook/whatsapp")
async def cloud_webhook(request: Request) -> dict:
    from paytrail.channel.whatsapp_cloud import verify_signature

    body = await request.body()
    if not verify_signature(body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(401, "bad signature")
    return {"accepted": ingest(get_provider().parse_webhook(await request.json()))}


@router.post("/api/uploads")
async def clerk_upload(file: UploadFile, sender: str = "clerk") -> dict:
    """The clerk uploads a remittance, Form 168 or any document from the dashboard."""
    data = await file.read()
    item = Inbound(provider_message_id=f"upload.{clock.now().timestamp()}.{file.filename}", sender=sender,
                   kind="document", ts=clock.now(), media=data, mime=file.content_type, filename=file.filename)
    return {"accepted": ingest([item])}
