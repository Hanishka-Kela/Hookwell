import os

from fastapi import APIRouter, HTTPException, Request

from app.security.signatures import (
    verify_signature,
    verify_timestamp,
)

router = APIRouter()


@router.post("/webhooks")
async def receive_webhook(request: Request):
    signature = request.headers.get("X-Hookwell-Signature")
    timestamp_header = request.headers.get("X-Hookwell-Timestamp")

    if not signature or len(signature) != 64 or any(c not in "0123456789abcdef" for c in signature):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    if not timestamp_header:
        raise HTTPException(
            status_code=400,
            detail="Missing timestamp",
        )

    if (
        not timestamp_header.isascii()
        or not timestamp_header.isdecimal()
        or len(timestamp_header) > 20
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid timestamp",
        )

    timestamp = int(timestamp_header)

    if str(timestamp) != timestamp_header:
        raise HTTPException(
            status_code=400,
            detail="Invalid timestamp",
        )

    secret = os.environ.get("WEBHOOK_SECRET")

    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Webhook verification unavailable",
        )

    raw_payload = await request.body()

    if not verify_signature(secret, timestamp, raw_payload, signature):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    if not verify_timestamp(timestamp):
        raise HTTPException(
            status_code=400,
            detail="Expired or invalid timestamp",
        )

    return {"status": "verified"}
