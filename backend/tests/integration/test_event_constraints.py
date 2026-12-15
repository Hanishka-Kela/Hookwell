import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.models.event import Event, EventStatus


def test_duplicate_event(db_session: Session) -> None:
    event1 = Event(
        provider="razorpay",
        event_id="evt_001",
        event_type="payment.captured",
        raw_payload=b"{}",
    )

    event2 = Event(
        provider="razorpay",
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
        provider="razorpay",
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
        provider="razorpay",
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
        db_session.execute(text("SELECT CAST('UNKNOWN' AS event_status)"))

    assert exc_info.value.orig.sqlstate == "22P02"
