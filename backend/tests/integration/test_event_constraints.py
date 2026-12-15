import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.models.event import Event, EventStatus

EVENT_ID = "evt_001"
PROVIDER = "test_gateway"


def test_duplicate_event(db_session: Session) -> None:
    event1 = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    event2 = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    db_session.add(event1)
    db_session.flush()

    db_session.add(event2)

    with pytest.raises(IntegrityError) as exc_info:
        db_session.flush()

    assert exc_info.value.orig.diag.constraint_name == "uq_events_provider_event_id"


def test_processed_without_timestamp(db_session: Session) -> None:
    event = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
        status=EventStatus.PROCESSED,
        processed_at=None,
    )

    db_session.add(event)

    with pytest.raises(IntegrityError) as exc_info:
        db_session.flush()

    assert exc_info.value.orig.diag.constraint_name == "ck_events_processed_at_consistency"


def test_negative_attempt_count(db_session: Session) -> None:
    event = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
        attempt_count=-1,
    )

    db_session.add(event)

    with pytest.raises(IntegrityError) as exc_info:
        db_session.flush()

    assert exc_info.value.orig.diag.constraint_name == "ck_events_attempt_count_non_negative"


def test_invalid_status(db_session: Session) -> None:
    with pytest.raises(DataError) as exc_info:
        db_session.execute(
            text("""
                INSERT INTO events (
                    id,
                    provider,
                    event_id,
                    event_type,
                    raw_payload,
                    status
                )
                VALUES (
                    :id,
                    :provider,
                    :event_id,
                    'payment.captured',
                    :payload,
                    'UNKNOWN'
                )
            """),
            {
                "id": uuid.uuid4(),
                "provider": PROVIDER,
                "event_id": EVENT_ID,
                "payload": b"{}",
            },
        )

    assert exc_info.value.orig.sqlstate == "22P02"
    assert "event_status" in exc_info.value.orig.diag.message_primary


def test_pending_with_processed_timestamp(
    db_session: Session,
) -> None:
    event = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
        status=EventStatus.PENDING,
        processed_at=datetime.now(UTC),
    )

    db_session.add(event)

    with pytest.raises(IntegrityError) as exc_info:
        db_session.flush()

    assert exc_info.value.orig.diag.constraint_name == "ck_events_processed_at_consistency"


def test_same_event_id_different_providers(
    db_session: Session,
) -> None:
    event1 = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    event2 = Event(
        provider="another_gateway",
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    db_session.add_all([event1, event2])
    db_session.flush()

    count = db_session.scalar(
        select(func.count()).select_from(Event).where(Event.event_id == EVENT_ID)
    )

    assert count == 2


def test_valid_pending_event(db_session: Session) -> None:
    event = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    db_session.add(event)
    db_session.flush()

    assert event.id is not None
    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 0
    assert event.received_at is not None
    assert event.next_attempt_at is not None
    assert event.processed_at is None


def test_valid_processed_event(db_session: Session) -> None:
    event = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
        status=EventStatus.PROCESSED,
        processed_at=datetime.now(UTC),
    )

    db_session.add(event)
    db_session.flush()

    assert event.id is not None
    assert event.status == EventStatus.PROCESSED
    assert event.processed_at is not None


def test_dead_with_processed_timestamp(
    db_session: Session,
) -> None:
    event = Event(
        provider=PROVIDER,
        event_id=EVENT_ID,
        event_type="payment.captured",
        raw_payload=b"{}",
        status=EventStatus.DEAD,
        processed_at=datetime.now(UTC),
    )

    db_session.add(event)

    with pytest.raises(IntegrityError) as exc_info:
        db_session.flush()

    assert exc_info.value.orig.diag.constraint_name == "ck_events_processed_at_consistency"
