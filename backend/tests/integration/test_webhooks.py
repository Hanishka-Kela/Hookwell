import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.db import SessionLocal
from app.main import app
from app.models.event import Event, EventStatus
from app.security.signatures import generate_signature

SECRET = "test_webhook_secret"

PAYLOAD = {
    "event_id": "evt_001",
    "event_type": "payment.captured",
    "payment_id": "pay_001",
}


@pytest.fixture
def client(clean_events, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)

    with TestClient(app) as test_client:
        yield test_client


def create_headers(
    raw_payload: bytes,
    timestamp: int | None = None,
    secret: str = SECRET,
) -> dict[str, str]:
    if timestamp is None:
        timestamp = int(time.time())

    signature = generate_signature(
        secret,
        timestamp,
        raw_payload,
    )

    return {
        "X-Hookwell-Signature": signature,
        "X-Hookwell-Timestamp": str(timestamp),
        "Content-Type": "application/json",
    }


def count_events() -> int:
    with SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(Event))


def test_valid_webhook(client):
    raw_payload = json.dumps(PAYLOAD).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 200
    assert response.json() == {"status": "accepted"}
    assert count_events() == 1

    with SessionLocal() as session:
        event = session.scalars(select(Event)).one()

        assert event.event_id == PAYLOAD["event_id"]
        assert event.event_type == PAYLOAD["event_type"]
        assert event.provider_payment_id == PAYLOAD["payment_id"]
        assert event.provider == "test_gateway"
        assert event.raw_payload == raw_payload
        assert event.status == EventStatus.PENDING
        assert event.attempt_count == 0
        assert event.processed_at is None


def test_duplicate_webhook(client):
    raw_payload = json.dumps(PAYLOAD).encode()
    headers = create_headers(raw_payload)

    first = client.post(
        "/webhooks",
        content=raw_payload,
        headers=headers,
    )

    second = client.post(
        "/webhooks",
        content=raw_payload,
        headers=headers,
    )

    assert first.status_code == 200
    assert first.json() == {"status": "accepted"}

    assert second.status_code == 200
    assert second.json() == {"status": "duplicate"}

    assert count_events() == 1


def test_invalid_signature(client):
    raw_payload = json.dumps(PAYLOAD).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(
            raw_payload,
            secret="wrong_secret",
        ),
    )

    assert response.status_code == 401
    assert count_events() == 0


def test_missing_signature(client):
    raw_payload = json.dumps(PAYLOAD).encode()
    headers = create_headers(raw_payload)

    del headers["X-Hookwell-Signature"]

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=headers,
    )

    assert response.status_code == 401
    assert count_events() == 0


def test_tampered_payload(client):
    raw_payload = json.dumps(PAYLOAD).encode()
    headers = create_headers(raw_payload)

    tampered_payload = json.dumps({**PAYLOAD, "payment_id": "pay_999"}).encode()

    response = client.post(
        "/webhooks",
        content=tampered_payload,
        headers=headers,
    )

    assert response.status_code == 401
    assert count_events() == 0


def test_expired_timestamp(client):
    raw_payload = json.dumps(PAYLOAD).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(
            raw_payload,
            timestamp=int(time.time()) - 600,
        ),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_future_timestamp(client):
    raw_payload = json.dumps(PAYLOAD).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(
            raw_payload,
            timestamp=int(time.time()) + 600,
        ),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_missing_timestamp(client):
    raw_payload = json.dumps(PAYLOAD).encode()
    headers = create_headers(raw_payload)

    del headers["X-Hookwell-Timestamp"]

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=headers,
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_invalid_json(client):
    raw_payload = b'{"event_id":'

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_json_not_object(client):
    raw_payload = b'["evt_001", "pay_001"]'

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_missing_event_id(client):
    payload = PAYLOAD.copy()
    del payload["event_id"]

    raw_payload = json.dumps(payload).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_missing_event_type(client):
    payload = PAYLOAD.copy()
    del payload["event_type"]

    raw_payload = json.dumps(payload).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_invalid_payment_id(client):
    raw_payload = json.dumps({**PAYLOAD, "payment_id": 123}).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 400
    assert count_events() == 0


def test_missing_secret(client, monkeypatch):
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)

    raw_payload = json.dumps(PAYLOAD).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 503
    assert count_events() == 0


def test_database_failure(client, monkeypatch):
    def failing_store_event(*args, **kwargs):
        raise OperationalError(
            None,
            None,
            Exception("Simulated database failure"),
        )

    monkeypatch.setattr(
        "app.routes.webhooks.store_event",
        failing_store_event,
    )

    raw_payload = json.dumps(PAYLOAD).encode()

    response = client.post(
        "/webhooks",
        content=raw_payload,
        headers=create_headers(raw_payload),
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Unable to store webhook",
    }

    assert count_events() == 0


def test_concurrent_duplicate_webhooks(client):
    raw_payload = json.dumps(PAYLOAD).encode()
    headers = create_headers(raw_payload)

    barrier = Barrier(2, timeout=5)

    def send_webhook():
        barrier.wait()

        return client.post(
            "/webhooks",
            content=raw_payload,
            headers=headers,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(send_webhook)
        second_future = executor.submit(send_webhook)

        first = first_future.result()
        second = second_future.result()

    assert first.status_code == 200
    assert second.status_code == 200

    statuses = sorted(
        [
            first.json()["status"],
            second.json()["status"],
        ]
    )

    assert statuses == ["accepted", "duplicate"]
    assert count_events() == 1
