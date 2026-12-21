from threading import Event

import pytest
from sqlalchemy.exc import OperationalError

from app import worker


@pytest.fixture
def shutdown_flag(monkeypatch):
    flag = Event()

    monkeypatch.setattr(worker, "shutdown_event", flag)

    # Avoid changing the pytest process's signal handlers.
    monkeypatch.setattr(
        worker.signal,
        "signal",
        lambda *args: None,
    )

    return flag


def test_worker_shutdown_signal(shutdown_flag):
    assert not shutdown_flag.is_set()

    worker.handle_shutdown(None, None)

    assert shutdown_flag.is_set()


def test_worker_does_not_poll_after_shutdown(
    monkeypatch,
    shutdown_flag,
):
    def unexpected_processing():
        pytest.fail("Worker should not process after shutdown")

    monkeypatch.setattr(
        worker,
        "process_next_event",
        unexpected_processing,
    )

    shutdown_flag.set()

    worker.run_worker()


def test_worker_waits_when_queue_empty(
    monkeypatch,
    shutdown_flag,
):
    delays = []

    def fake_wait(timeout):
        delays.append(timeout)
        shutdown_flag.set()

    monkeypatch.setattr(
        worker,
        "process_next_event",
        lambda: False,
    )

    monkeypatch.setattr(
        shutdown_flag,
        "wait",
        fake_wait,
    )

    worker.run_worker()

    assert delays == [worker.POLL_INTERVAL]


def test_worker_continues_without_waiting_after_success(
    monkeypatch,
    shutdown_flag,
):
    calls = []

    def fake_process():
        calls.append("processed")

        if len(calls) == 3:
            shutdown_flag.set()

        return True

    def unexpected_wait(timeout):
        pytest.fail("Worker should not wait after success")

    monkeypatch.setattr(
        worker,
        "process_next_event",
        fake_process,
    )

    monkeypatch.setattr(
        shutdown_flag,
        "wait",
        unexpected_wait,
    )

    worker.run_worker()

    assert len(calls) == 3


def test_worker_recovers_from_database_failure(
    monkeypatch,
    shutdown_flag,
):
    calls = []
    delays = []

    def fake_process():
        calls.append("attempt")

        if len(calls) == 1:
            raise OperationalError(
                None,
                None,
                Exception("Database unavailable"),
            )

        shutdown_flag.set()

        return True

    def fake_wait(timeout):
        delays.append(timeout)

    monkeypatch.setattr(
        worker,
        "process_next_event",
        fake_process,
    )

    monkeypatch.setattr(
        shutdown_flag,
        "wait",
        fake_wait,
    )

    worker.run_worker()

    assert len(calls) == 2
    assert delays == [worker.DATABASE_RETRY_DELAY]


def test_worker_does_not_hide_programming_errors(
    monkeypatch,
    shutdown_flag,
):
    def unexpected_failure():
        raise RuntimeError("Programming error")

    monkeypatch.setattr(
        worker,
        "process_next_event",
        unexpected_failure,
    )

    with pytest.raises(RuntimeError):
        worker.run_worker()
