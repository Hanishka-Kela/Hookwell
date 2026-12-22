import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import SessionLocal
from app.main import app
from app.models.event import Event, EventStatus
from app.models.ledger import LedgerTransaction
from app.services.ledger import post_ledger_entries


@pytest.fixture
def client(clean_events):
    with TestClient(app) as test_client:
        yield test_client


def create_event(
    event_id: str,
    status: EventStatus = EventStatus.PENDING,
    amount: int = 50000,
) -> Event:
    payload = {
        "event_id": event_id,
        "event_type": "payment.captured",
        "payment_id": f"pay_{event_id}",
        "amount": amount,
        "currency": "INR",
    }
    processed_at = datetime.now(UTC) if status == EventStatus.PROCESSED else None

    with SessionLocal.begin() as session:
        event = Event(
            provider="test_gateway",
            event_id=event_id,
            event_type="payment.captured",
            provider_payment_id=payload["payment_id"],
            raw_payload=json.dumps(payload).encode(),
            status=status,
            processed_at=processed_at,
        )
        session.add(event)
        session.flush()

        if status == EventStatus.PROCESSED:
            post_ledger_entries(session, event)

    return event


def test_overview_uses_database_counts(client):
    create_event("evt_processed", EventStatus.PROCESSED)
    create_event("evt_pending")
    create_event("evt_dead", EventStatus.DEAD)

    response = client.get("/api/dashboard/overview")

    assert response.status_code == 200
    assert response.json() == {
        "events": {
            "total": 3,
            "processed": 1,
            "pending": 1,
            "dead": 1,
        },
        "ledger_transactions": 1,
        "health": {
            "api": "healthy",
            "database": "connected",
        },
    }


def test_events_support_filter_search_pagination_and_detail(client):
    event = create_event("evt_find_me", amount=12345)
    create_event("evt_other", EventStatus.DEAD)

    response = client.get(
        "/api/dashboard/events",
        params={"status": "PENDING", "search": "find", "page": 1, "page_size": 1},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["pagination"] == {"page": 1, "page_size": 1, "total": 1, "pages": 1}
    assert data["items"][0]["event_id"] == "evt_find_me"
    assert data["items"][0]["amount"] == 12345

    detail = client.get(f"/api/dashboard/events/{event.id}")

    assert detail.status_code == 200
    assert detail.json()["raw_payload"]["amount"] == 12345
    assert "x-hookwell-signature" not in json.dumps(detail.json()).lower()


def test_ledger_returns_balanced_entries_in_paise(client):
    create_event("evt_ledger", EventStatus.PROCESSED, amount=98765)

    response = client.get("/api/dashboard/ledger")

    assert response.status_code == 200
    data = response.json()
    assert data["pagination"]["total"] == 1
    assert data["items"][0]["event_id"] == "evt_ledger"
    entries = data["items"][0]["entries"]
    assert {entry["direction"] for entry in entries} == {"DEBIT", "CREDIT"}
    assert {entry["amount"] for entry in entries} == {98765}
    assert {entry["account"] for entry in entries} == {"cash", "merchant_payable"}


def test_missing_event_returns_not_found(client):
    response = client.get("/api/dashboard/events/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404


@pytest.fixture
def simulator_client(clean_events, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "test_webhook_secret")
    monkeypatch.setenv("HOOKWELL_ENABLE_SIMULATOR", "true")

    with TestClient(app) as test_client:
        yield test_client


def test_simulator_delivers_signed_duplicate(simulator_client):
    response = simulator_client.post(
        "/api/simulator/deliveries",
        json={"event_type": "refund.processed", "amount": 25050, "duplicate": True},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["amount"] == 25050
    assert data["responses"] == [
        {"status_code": 200, "body": {"status": "accepted"}},
        {"status_code": 200, "body": {"status": "duplicate"}},
    ]
    assert "signature" not in json.dumps(data).lower()

    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(Event)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerTransaction)) == 0


def test_simulator_is_disabled_without_explicit_flag(client, monkeypatch):
    monkeypatch.delenv("HOOKWELL_ENABLE_SIMULATOR", raising=False)

    response = client.post(
        "/api/simulator/deliveries",
        json={"event_type": "payment.captured", "amount": 100, "duplicate": False},
    )

    assert response.status_code == 404
