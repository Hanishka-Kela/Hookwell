import json
import logging
import os

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.db import SessionLocal
from app.models.event import Event
from app.security.signatures import verify_signature, verify_timestamp

logger = logging.getLogger(__name__)
router = APIRouter()


def store_event(
    event_id: str,
    event_type: str,
    payment_id: str | None,
    raw_payload: bytes,
) -> str:
    with SessionLocal() as session:
        event = Event(
            provider="test_gateway",
            event_id=event_id,
            event_type=event_type,
            provider_payment_id=payment_id,
            raw_payload=raw_payload,
        )

        try:
            session.add(event)
            session.commit()

        except IntegrityError as exc:
            session.rollback()

            if (
                exc.orig.sqlstate == "23505"
                and exc.orig.diag.constraint_name == "uq_events_provider_event_id"
            ):
                return "duplicate"

            raise

        return "accepted"


@router.post("/webhooks")
async def receive_webhook(request: Request):
    # Extract headers
    signature = request.headers.get("X-Hookwell-Signature")
    timestamp_header = request.headers.get("X-Hookwell-Timestamp")

    # Validate signature format
    if not signature or len(signature) != 64 or any(c not in "0123456789abcdef" for c in signature):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    # Validate timestamp format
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

    # Retrieve shared secret
    secret = os.environ.get("WEBHOOK_SECRET")

    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Webhook verification unavailable",
        )

    # Read original request body
    raw_payload = await request.body()

    # Verify signature
    if not verify_signature(secret, timestamp, raw_payload, signature):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    # Verify timestamp
    if not verify_timestamp(timestamp):
        raise HTTPException(
            status_code=400,
            detail="Expired or invalid timestamp",
        )

    # Parse JSON
    try:
        payload = json.loads(raw_payload)
    except (ValueError, RecursionError):
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON payload",
        ) from None

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=400,
            detail="Payload must be a JSON object",
        )

    # Extract event details
    event_id = payload.get("event_id")
    event_type = payload.get("event_type")
    payment_id = payload.get("payment_id")

    # Validate event details
    if not isinstance(event_id, str) or not event_id.strip():
        raise HTTPException(
            status_code=400,
            detail="Invalid event ID",
        )

    if not isinstance(event_type, str) or not event_type.strip():
        raise HTTPException(
            status_code=400,
            detail="Invalid event type",
        )

    if payment_id is not None and (not isinstance(payment_id, str) or not payment_id.strip()):
        raise HTTPException(
            status_code=400,
            detail="Invalid payment ID",
        )

    # Store event in PostgreSQL
    try:
        result = await run_in_threadpool(
            store_event,
            event_id,
            event_type,
            payment_id,
            raw_payload,
        )

    except SQLAlchemyError as exc:
        logger.error(
            "Failed to store webhook. Error type: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=503,
            detail="Unable to store webhook",
        ) from None

    # Acknowledge only after successful storage or confirmed duplicate
    return {"status": result}
