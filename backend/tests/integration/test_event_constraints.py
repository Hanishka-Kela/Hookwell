import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.event import Event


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