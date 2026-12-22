import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app import worker
from app.db import SessionLocal
from app.models.event import Event, EventStatus
from app.models.ledger import (
    Direction,
    LedgerEntry,
    LedgerTransaction,
)

pytestmark = pytest.mark.usefixtures("clean_events")


def create_event(
    event_type="payment.captured",
    amount=50000,
    currency="INR",
):
    payload = {
        "event_id": "evt_ledger_001",
        "event_type": event_type,
        "payment_id": "pay_001",
        "amount": amount,
        "currency": currency,
    }

    with SessionLocal.begin() as session:
        event = Event(
            provider="test_gateway",
            event_id=payload["event_id"],
            event_type=event_type,
            provider_payment_id=payload["payment_id"],
            raw_payload=json.dumps(payload).encode(),
            next_attempt_at=datetime.now(UTC) - timedelta(seconds=10),
        )

        session.add(event)
        session.flush()

        return event.id


def get_event(event_id):
    with SessionLocal() as session:
        return session.get(Event, event_id)


def get_entries(event_id):
    with SessionLocal() as session:
        statement = (
            select(LedgerEntry)
            .join(
                LedgerTransaction,
                LedgerEntry.transaction_id == LedgerTransaction.id,
            )
            .where(LedgerTransaction.event_id == event_id)
        )

        return session.scalars(statement).all()


def count_ledger_records():
    with SessionLocal() as session:
        transactions = session.scalar(select(func.count()).select_from(LedgerTransaction))

        entries = session.scalar(select(func.count()).select_from(LedgerEntry))

        return transactions, entries


# --------------------------------------------------
# Payment and refund tests
# --------------------------------------------------


def test_payment_creates_ledger_entries():
    event_id = create_event()

    assert worker.process_next_event() is True

    entries = get_entries(event_id)

    assert len(entries) == 2

    debit = next(entry for entry in entries if entry.direction == Direction.DEBIT)

    credit = next(entry for entry in entries if entry.direction == Direction.CREDIT)

    assert debit.account == "cash"
    assert credit.account == "merchant_payable"

    assert debit.amount == 50000
    assert credit.amount == 50000

    assert count_ledger_records() == (1, 2)


def test_refund_creates_reverse_entries():
    event_id = create_event(
        event_type="refund.processed",
        amount=20000,
    )

    assert worker.process_next_event() is True

    entries = get_entries(event_id)

    assert len(entries) == 2

    debit = next(entry for entry in entries if entry.direction == Direction.DEBIT)

    credit = next(entry for entry in entries if entry.direction == Direction.CREDIT)

    assert debit.account == "merchant_payable"
    assert credit.account == "cash"

    assert debit.amount == 20000
    assert credit.amount == 20000

    assert count_ledger_records() == (1, 2)


def test_ledger_is_balanced():
    event_id = create_event(amount=75000)

    assert worker.process_next_event() is True

    entries = get_entries(event_id)

    total_debit = sum(entry.amount for entry in entries if entry.direction == Direction.DEBIT)

    total_credit = sum(entry.amount for entry in entries if entry.direction == Direction.CREDIT)

    assert len(entries) == 2
    assert total_debit == total_credit == 75000


def test_event_marked_processed_after_ledger_posting():
    event_id = create_event()

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.PROCESSED
    assert event.processed_at is not None
    assert event.last_error is None

    assert count_ledger_records() == (1, 2)


# --------------------------------------------------
# Invalid payment tests
# --------------------------------------------------


@pytest.mark.parametrize(
    "amount",
    [
        0,
        -500,
        10.5,
        "50000",
        None,
        True,
        2**63,
    ],
)
def test_invalid_amount(amount):
    event_id = create_event(amount=amount)

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.DEAD
    assert event.attempt_count == 1
    assert event.last_error == "Invalid amount"
    assert event.processed_at is None

    assert count_ledger_records() == (0, 0)


def test_unsupported_currency():
    event_id = create_event(currency="USD")

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.DEAD
    assert event.last_error == "Unsupported currency"
    assert event.attempt_count == 1

    assert count_ledger_records() == (0, 0)


def test_unsupported_event_type():
    event_id = create_event(
        event_type="payment.unknown",
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.DEAD
    assert event.last_error == "Unsupported event type"

    assert count_ledger_records() == (0, 0)


def test_invalid_json_payload():
    event_id = create_event()

    with SessionLocal.begin() as session:
        event = session.get(Event, event_id)
        event.raw_payload = b'{"amount":'

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.DEAD
    assert event.last_error == "Invalid event payload"

    assert count_ledger_records() == (0, 0)


# --------------------------------------------------
# Idempotency tests
# --------------------------------------------------


def test_event_not_posted_twice():
    create_event()

    assert worker.process_next_event() is True
    assert worker.process_next_event() is False

    assert count_ledger_records() == (1, 2)


# --------------------------------------------------
# Atomic rollback tests
# --------------------------------------------------


def test_ledger_rollback_on_retryable_failure(monkeypatch):
    event_id = create_event()

    original_process = worker.process_event

    def failing_process(session, event):
        original_process(session, event)

        session.flush()

        raise worker.RetryableProcessingError("Failure after ledger insertion")

    monkeypatch.setattr(
        worker,
        "process_event",
        failing_process,
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 1
    assert event.processed_at is None
    assert event.last_error == "RetryableProcessingError"

    assert count_ledger_records() == (0, 0)


def test_ledger_rollback_on_unexpected_failure(monkeypatch):
    event_id = create_event()

    original_process = worker.process_event

    def failing_process(session, event):
        original_process(session, event)

        session.flush()

        raise RuntimeError("Unexpected failure")

    monkeypatch.setattr(
        worker,
        "process_event",
        failing_process,
    )

    with pytest.raises(RuntimeError):
        worker.process_next_event()

    event = get_event(event_id)

    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 0
    assert event.processed_at is None

    assert count_ledger_records() == (0, 0)


def test_successful_processing_after_retry(monkeypatch):
    event_id = create_event()

    original_process = worker.process_event

    def failing_process(session, event):
        original_process(session, event)
        session.flush()

        raise worker.RetryableProcessingError("Temporary failure")

    monkeypatch.setattr(
        worker,
        "process_event",
        failing_process,
    )

    assert worker.process_next_event() is True
    assert count_ledger_records() == (0, 0)

    # Make the event eligible for retry immediately.
    with SessionLocal.begin() as session:
        event = session.get(Event, event_id)

        event.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

    # Restore the actual processing function.
    monkeypatch.setattr(
        worker,
        "process_event",
        original_process,
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.PROCESSED
    assert event.attempt_count == 1
    assert event.last_error is None

    assert count_ledger_records() == (1, 2)
