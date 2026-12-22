import json
import math
import uuid

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.db import SessionLocal
from app.models.event import Event, EventStatus
from app.models.ledger import LedgerEntry, LedgerTransaction

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def _payload(event: Event) -> dict | list | str | int | float | bool | None:
    try:
        return json.loads(event.raw_payload)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return event.raw_payload.decode("utf-8", errors="replace")


def _amount(event: Event) -> int | None:
    payload = _payload(event)

    if isinstance(payload, dict) and type(payload.get("amount")) is int:
        return payload["amount"]

    return None


def _event_summary(event: Event) -> dict:
    return {
        "id": str(event.id),
        "event_id": event.event_id,
        "event_type": event.event_type,
        "status": event.status.value,
        "amount": _amount(event),
        "currency": "INR",
        "received_at": event.received_at,
        "processed_at": event.processed_at,
        "attempt_count": event.attempt_count,
        "last_error": event.last_error,
    }


def get_overview() -> dict:
    with SessionLocal() as session:
        status_rows = session.execute(
            select(Event.status, func.count()).group_by(Event.status)
        ).all()
        status_counts = {status.value: count for status, count in status_rows}
        total_transactions = session.scalar(
            select(func.count()).select_from(LedgerTransaction)
        )

    processed = status_counts.get(EventStatus.PROCESSED.value, 0)
    pending = status_counts.get(EventStatus.PENDING.value, 0)
    dead = status_counts.get(EventStatus.DEAD.value, 0)

    return {
        "events": {
            "total": processed + pending + dead,
            "processed": processed,
            "pending": pending,
            "dead": dead,
        },
        "ledger_transactions": total_transactions or 0,
        "health": {
            "api": "healthy",
            "database": "connected",
        },
    }


@router.get("/overview")
async def overview():
    try:
        return await run_in_threadpool(get_overview)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from None


def get_events(
    status: EventStatus | None,
    search: str | None,
    page: int,
    page_size: int,
) -> dict:
    filters = []

    if status is not None:
        filters.append(Event.status == status)

    if search:
        filters.append(Event.event_id.contains(search, autoescape=True))

    with SessionLocal() as session:
        total = session.scalar(
            select(func.count()).select_from(Event).where(*filters)
        ) or 0
        events = session.scalars(
            select(Event)
            .where(*filters)
            .order_by(Event.received_at.desc(), Event.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

    return {
        "items": [_event_summary(event) for event in events],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": math.ceil(total / page_size),
        },
    }


@router.get("/events")
async def events(
    status: EventStatus | None = None,
    search: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    normalized_search = search.strip() if search and search.strip() else None

    try:
        return await run_in_threadpool(
            get_events,
            status,
            normalized_search,
            page,
            page_size,
        )
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from None


def get_event(event_database_id: uuid.UUID) -> dict | None:
    with SessionLocal() as session:
        event = session.get(Event, event_database_id)

        if event is None:
            return None

        result = _event_summary(event)
        result.update(
            {
                "provider": event.provider,
                "provider_payment_id": event.provider_payment_id,
                "event_created_at": event.event_created_at,
                "next_attempt_at": event.next_attempt_at,
                "raw_payload": _payload(event),
            }
        )

        return result


@router.get("/events/{event_database_id}")
async def event_detail(event_database_id: uuid.UUID):
    try:
        event = await run_in_threadpool(get_event, event_database_id)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from None

    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")

    return event


def get_ledger(page: int, page_size: int) -> dict:
    with SessionLocal() as session:
        total = session.scalar(
            select(func.count()).select_from(LedgerTransaction)
        ) or 0
        transaction_rows = session.execute(
            select(LedgerTransaction, Event)
            .join(Event, LedgerTransaction.event_id == Event.id)
            .order_by(LedgerTransaction.created_at.desc(), LedgerTransaction.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        transaction_ids = [transaction.id for transaction, _ in transaction_rows]
        entries_by_transaction: dict[uuid.UUID, list[dict]] = {
            transaction_id: [] for transaction_id in transaction_ids
        }

        if transaction_ids:
            entries = session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.transaction_id.in_(transaction_ids))
                .order_by(LedgerEntry.direction, LedgerEntry.id)
            ).all()

            for entry in entries:
                entries_by_transaction[entry.transaction_id].append(
                    {
                        "id": str(entry.id),
                        "account": entry.account,
                        "direction": entry.direction.value,
                        "amount": entry.amount,
                        "currency": "INR",
                    }
                )

    return {
        "items": [
            {
                "id": str(transaction.id),
                "event_id": event.event_id,
                "event_database_id": str(event.id),
                "event_type": event.event_type,
                "created_at": transaction.created_at,
                "entries": entries_by_transaction[transaction.id],
            }
            for transaction, event in transaction_rows
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": math.ceil(total / page_size),
        },
    }


@router.get("/ledger")
async def ledger(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    try:
        return await run_in_threadpool(get_ledger, page, page_size)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from None
