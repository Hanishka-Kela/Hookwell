from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import func, select

from app import worker
from app.db import SessionLocal
from app.models.event import Event, EventStatus

pytestmark = pytest.mark.usefixtures("clean_events")


def create_event(
    event_id: str = "evt_001",
    status: EventStatus = EventStatus.PENDING,
    attempt_count: int = 0,
    next_attempt_at: datetime | None = None,
):
    if next_attempt_at is None:
        next_attempt_at = datetime.now(UTC) - timedelta(seconds=10)

    with SessionLocal.begin() as session:
        event = Event(
            provider="test_gateway",
            event_id=event_id,
            event_type="payment.captured",
            provider_payment_id=f"pay_{event_id}",
            raw_payload=b"{}",
            status=status,
            attempt_count=attempt_count,
            next_attempt_at=next_attempt_at,
            processed_at=(datetime.now(UTC) if status == EventStatus.PROCESSED else None),
        )

        session.add(event)
        session.flush()

        return event.id


def get_event(event_id):
    with SessionLocal() as session:
        return session.get(Event, event_id)


def count_events() -> int:
    with SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(Event))


def successful_processing(session, event):
    pass


def failed_processing(session, event):
    raise worker.RetryableProcessingError("Simulated processing failure")


# --------------------------------------------------
# Event claiming tests
# --------------------------------------------------


def test_claim_pending_event():
    event_id = create_event()

    with SessionLocal.begin() as session:
        event = worker.claim_next_event(session)

        assert event is not None
        assert event.id == event_id


def test_empty_queue():
    with SessionLocal.begin() as session:
        assert worker.claim_next_event(session) is None


def test_future_event_not_claimed():
    create_event(next_attempt_at=datetime.now(UTC) + timedelta(minutes=5))

    with SessionLocal.begin() as session:
        assert worker.claim_next_event(session) is None


@pytest.mark.parametrize(
    "status",
    [EventStatus.PROCESSED, EventStatus.DEAD],
)
def test_non_pending_event_not_claimed(status):
    create_event(status=status)

    with SessionLocal.begin() as session:
        assert worker.claim_next_event(session) is None


def test_oldest_eligible_event_claimed_first():
    now = datetime.now(UTC)

    create_event(
        event_id="evt_newer",
        next_attempt_at=now - timedelta(seconds=10),
    )

    oldest_id = create_event(
        event_id="evt_oldest",
        next_attempt_at=now - timedelta(seconds=60),
    )

    with SessionLocal.begin() as session:
        event = worker.claim_next_event(session)

        assert event is not None
        assert event.id == oldest_id


# --------------------------------------------------
# Row locking and concurrency tests
# --------------------------------------------------


def test_locked_event_is_skipped():
    event_id = create_event()

    with SessionLocal.begin() as first_session:
        first_event = worker.claim_next_event(first_session)

        assert first_event is not None
        assert first_event.id == event_id

        with SessionLocal.begin() as second_session:
            second_event = worker.claim_next_event(second_session)

            assert second_event is None


def test_locked_event_does_not_block_other_events():
    first_id = create_event(event_id="evt_001")
    second_id = create_event(event_id="evt_002")

    with SessionLocal.begin() as first_session:
        first_event = worker.claim_next_event(first_session)

        assert first_event is not None

        with SessionLocal.begin() as second_session:
            second_event = worker.claim_next_event(second_session)

            assert second_event is not None

            assert {first_event.id, second_event.id} == {
                first_id,
                second_id,
            }


def test_event_available_after_rollback():
    event_id = create_event()

    with SessionLocal() as first_session:
        event = worker.claim_next_event(first_session)

        assert event is not None
        assert event.id == event_id

        first_session.rollback()

    with SessionLocal.begin() as second_session:
        event = worker.claim_next_event(second_session)

        assert event is not None
        assert event.id == event_id


def test_three_workers_claim_different_events():
    expected_ids = {create_event(event_id=f"evt_{i}") for i in range(3)}

    barrier = Barrier(3, timeout=10)

    def claim_event():
        with SessionLocal.begin() as session:
            barrier.wait()

            event = worker.claim_next_event(session)

            # Keep all transactions open until every
            # worker has attempted to claim an event.
            barrier.wait()

            assert event is not None

            return event.id

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(claim_event) for _ in range(3)]

        claimed_ids = [future.result() for future in futures]

    assert len(set(claimed_ids)) == 3
    assert set(claimed_ids) == expected_ids


def test_three_workers_compete_for_one_event():
    event_id = create_event()

    barrier = Barrier(3, timeout=10)

    def claim_event():
        with SessionLocal.begin() as session:
            barrier.wait()

            event = worker.claim_next_event(session)

            # Ensure no worker releases its lock early.
            barrier.wait()

            return event.id if event is not None else None

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(claim_event) for _ in range(3)]

        results = [future.result() for future in futures]

    assert results.count(event_id) == 1
    assert results.count(None) == 2


# --------------------------------------------------
# Successful processing tests
# --------------------------------------------------


def test_process_next_event_success(monkeypatch):
    event_id = create_event()

    monkeypatch.setattr(
        worker,
        "process_event",
        successful_processing,
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.PROCESSED
    assert event.processed_at is not None
    assert event.attempt_count == 0
    assert event.last_error is None


def test_process_empty_queue():
    assert worker.process_next_event() is False


def test_processed_event_not_processed_again(monkeypatch):
    event_id = create_event()
    processed_ids = []

    def record_processing(session, event):
        processed_ids.append(event.id)

    monkeypatch.setattr(
        worker,
        "process_event",
        record_processing,
    )

    assert worker.process_next_event() is True
    assert worker.process_next_event() is False

    assert processed_ids == [event_id]


# --------------------------------------------------
# Retry and exponential backoff tests
# --------------------------------------------------


@pytest.mark.parametrize(
    ("attempt_count", "expected_delay"),
    [
        (1, 5),
        (2, 10),
        (3, 20),
        (4, 40),
        (5, 80),
        (6, 160),
        (7, 300),
        (8, 300),
    ],
)
def test_exponential_backoff(attempt_count, expected_delay):
    assert worker.calculate_retry_delay(attempt_count) == expected_delay


def test_failed_event_scheduled_for_retry(monkeypatch):
    event_id = create_event()

    monkeypatch.setattr(
        worker,
        "process_event",
        failed_processing,
    )

    before = datetime.now(UTC)

    assert worker.process_next_event() is True

    after = datetime.now(UTC)

    event = get_event(event_id)

    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 1
    assert event.last_error == "RetryableProcessingError"
    assert event.processed_at is None

    assert before + timedelta(seconds=5) <= event.next_attempt_at <= after + timedelta(seconds=5)


def test_failed_event_not_retried_immediately(monkeypatch):
    event_id = create_event()

    monkeypatch.setattr(
        worker,
        "process_event",
        failed_processing,
    )

    assert worker.process_next_event() is True
    assert worker.process_next_event() is False

    event = get_event(event_id)

    assert event.attempt_count == 1


def test_event_marked_dead_after_max_attempts(monkeypatch):
    event_id = create_event(
        attempt_count=worker.MAX_ATTEMPTS - 1,
    )

    monkeypatch.setattr(
        worker,
        "process_event",
        failed_processing,
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.DEAD
    assert event.attempt_count == worker.MAX_ATTEMPTS
    assert event.processed_at is None
    assert event.last_error == "RetryableProcessingError"

    assert worker.process_next_event() is False


def test_successful_retry_clears_last_error(monkeypatch):
    event_id = create_event(attempt_count=2)

    with SessionLocal.begin() as session:
        event = session.get(Event, event_id)
        event.last_error = "RetryableProcessingError"

    monkeypatch.setattr(
        worker,
        "process_event",
        successful_processing,
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    assert event.status == EventStatus.PROCESSED
    assert event.last_error is None
    assert event.attempt_count == 2
    assert event.processed_at is not None


# --------------------------------------------------
# Savepoint and rollback tests
# --------------------------------------------------


def test_savepoint_rolls_back_partial_changes(monkeypatch):
    event_id = create_event()

    def partially_failed_processing(session, event):
        session.add(
            Event(
                provider="test_gateway",
                event_id="partial_insert",
                event_type="payment.captured",
                raw_payload=b"{}",
            )
        )

        # Force the INSERT to reach PostgreSQL.
        session.flush()

        raise worker.RetryableProcessingError("Failure after database write")

    monkeypatch.setattr(
        worker,
        "process_event",
        partially_failed_processing,
    )

    assert worker.process_next_event() is True

    event = get_event(event_id)

    # The partial INSERT must be rolled back.
    assert count_events() == 1

    # Retry information must still be committed.
    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 1
    assert event.last_error == "RetryableProcessingError"
    assert event.processed_at is None


def test_unexpected_error_rolls_back_entire_transaction(
    monkeypatch,
):
    event_id = create_event()

    def unexpected_failure(session, event):
        event.status = EventStatus.PROCESSED
        event.processed_at = datetime.now(UTC)

        session.flush()

        raise RuntimeError("Unexpected programming error")

    monkeypatch.setattr(
        worker,
        "process_event",
        unexpected_failure,
    )

    with pytest.raises(RuntimeError):
        worker.process_next_event()

    event = get_event(event_id)

    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 0
    assert event.processed_at is None
    assert event.last_error is None


def test_unimplemented_processing_does_not_lose_event():
    event_id = create_event()

    with pytest.raises(NotImplementedError):
        worker.process_next_event()

    event = get_event(event_id)

    assert event.status == EventStatus.PENDING
    assert event.attempt_count == 0
    assert event.processed_at is None
