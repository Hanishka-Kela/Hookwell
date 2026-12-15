import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.models.event import Event, EventStatus


def test_duplicate_event(db_session: Session) -> None:
    event1 = Event(
        provider="test_gateway",
        event_id="evt_001",
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    event2 = Event(
        provider="test_gateway",
        event_id="evt_001",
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
        provider="test_gateway",
        event_id="evt_002",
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
        provider="test_gateway",
        event_id="evt_003",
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
                    id, provider, event_id,
                    event_type, raw_payload, status
                )
                VALUES (
                    :id, 'test_gateway', 'evt_004',
                    'payment.captured', :payload, 'UNKNOWN'
                )
            """),
            {
                "id": uuid.uuid4(),
                "payload": b"{}",
            },
        )

    assert exc_info.value.orig.sqlstate == "22P02"


def test_pending_with_processed_timestamp(
    db_session: Session,
) -> None:
    event = Event(
        provider="test_gateway",
        event_id="evt_005",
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
        provider="gateway_a",
        event_id="evt_006",
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    event2 = Event(
        provider="gateway_b",
        event_id="evt_006",
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    db_session.add_all([event1, event2])
    db_session.flush()

    assert event1.id != event2.id


def test_valid_pending_event(db_session: Session) -> None:
    event = Event(
        provider="test_gateway",
        event_id="evt_007",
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
        provider="test_gateway",
        event_id="evt_008",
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
