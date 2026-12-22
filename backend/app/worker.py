import logging
import signal
from datetime import UTC, datetime, timedelta
from threading import Event as ThreadEvent

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models.event import Event, EventStatus
from app.services.ledger import (
    PermanentProcessingError,
    post_ledger_entries,
)

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
BASE_RETRY_DELAY = 5
MAX_RETRY_DELAY = 300

POLL_INTERVAL = 1
DATABASE_RETRY_DELAY = 5

shutdown_event = ThreadEvent()


class RetryableProcessingError(Exception):
    pass


def claim_next_event(session: Session) -> Event | None:
    statement = (
        select(Event)
        .where(
            Event.status == EventStatus.PENDING,
            Event.next_attempt_at <= func.now(),
        )
        .order_by(Event.next_attempt_at, Event.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )

    return session.scalars(statement).first()


def calculate_retry_delay(attempt_count: int) -> int:
    return min(
        BASE_RETRY_DELAY * 2 ** (attempt_count - 1),
        MAX_RETRY_DELAY,
    )


def process_event(session: Session, event: Event) -> None:
    post_ledger_entries(session, event)


def handle_failure(event: Event, exc: Exception) -> None:
    event.attempt_count += 1
    event.last_error = type(exc).__name__

    if event.attempt_count >= MAX_ATTEMPTS:
        event.status = EventStatus.DEAD

        logger.error(
            "Event %s reached maximum attempts",
            event.id,
        )

        return

    delay = calculate_retry_delay(event.attempt_count)

    event.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)

    logger.warning(
        "Event %s scheduled for retry in %s seconds",
        event.id,
        delay,
    )


def process_next_event() -> bool:
    with SessionLocal.begin() as session:
        event = claim_next_event(session)

        if event is None:
            return False

        try:
            with session.begin_nested():
                process_event(session, event)

                event.status = EventStatus.PROCESSED
                event.processed_at = datetime.now(UTC)
                event.last_error = None

                session.flush()

        except PermanentProcessingError as exc:
            event.status = EventStatus.DEAD
            event.attempt_count += 1
            event.last_error = str(exc)

            logger.warning(
                "Event %s permanently failed: %s",
                event.id,
                event.last_error,
            )

        except RetryableProcessingError as exc:
            handle_failure(event, exc)

        return True


def handle_shutdown(signum, frame) -> None:
    shutdown_event.set()


def run_worker() -> None:
    signal.signal(signal.SIGTERM, handle_shutdown)
    signal.signal(signal.SIGINT, handle_shutdown)

    logger.info("Worker started")

    try:
        while not shutdown_event.is_set():
            try:
                handled = process_next_event()

                if not handled:
                    shutdown_event.wait(POLL_INTERVAL)

            except OperationalError as exc:
                logger.warning(
                    "Database operation failed: %s. Retrying in %s seconds",
                    type(exc).__name__,
                    DATABASE_RETRY_DELAY,
                )

                shutdown_event.wait(DATABASE_RETRY_DELAY)

    finally:
        logger.info("Worker stopped")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(process)d] %(message)s",
    )

    run_worker()
