import json
import os
import time
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.requests import Request as StarletteRequest

from app.routes.webhooks import receive_webhook
from app.security.signatures import generate_signature
from app.services.ledger import MAX_AMOUNT

router = APIRouter(prefix="/api/simulator", tags=["simulator"])


class SimulatorDelivery(BaseModel):
    event_type: Literal["payment.captured", "refund.processed"]
    amount: int = Field(gt=0, le=MAX_AMOUNT)
    duplicate: bool = False


def simulator_enabled() -> bool:
    return os.environ.get("HOOKWELL_ENABLE_SIMULATOR", "").lower() == "true"


async def dispatch_webhook(app, raw_payload: bytes, headers: dict[str, str]) -> dict:
    delivered = False

    async def receive():
        nonlocal delivered

        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}

        delivered = True
        return {"type": "http.request", "body": raw_payload, "more_body": False}

    request = StarletteRequest(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/webhooks",
            "raw_path": b"/webhooks",
            "query_string": b"",
            "headers": [
                (name.lower().encode(), value.encode()) for name, value in headers.items()
            ],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 8000),
            "app": app,
        },
        receive,
    )

    try:
        body = await receive_webhook(request)
        return {"status_code": 200, "body": body}
    except HTTPException as exc:
        return {"status_code": exc.status_code, "body": {"detail": exc.detail}}


@router.post("/deliveries")
async def create_delivery(delivery: SimulatorDelivery, request: Request):
    if not simulator_enabled():
        raise HTTPException(status_code=404, detail="Not found")

    secret = os.environ.get("WEBHOOK_SECRET")

    if not secret:
        raise HTTPException(status_code=503, detail="Webhook simulation unavailable")

    payload = {
        "event_id": f"evt_{uuid.uuid4().hex}",
        "event_type": delivery.event_type,
        "payment_id": f"pay_{uuid.uuid4().hex}",
        "amount": delivery.amount,
        "currency": "INR",
    }
    raw_payload = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = int(time.time())
    headers = {
        "content-type": "application/json",
        "x-hookwell-timestamp": str(timestamp),
        "x-hookwell-signature": generate_signature(secret, timestamp, raw_payload),
    }
    delivery_count = 2 if delivery.duplicate else 1
    responses = [
        await dispatch_webhook(request.app, raw_payload, headers) for _ in range(delivery_count)
    ]

    return {
        "event_id": payload["event_id"],
        "event_type": payload["event_type"],
        "amount": payload["amount"],
        "currency": payload["currency"],
        "duplicate_requested": delivery.duplicate,
        "responses": responses,
    }
