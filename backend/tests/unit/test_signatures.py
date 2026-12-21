from app.security.signatures import (
    generate_signature,
    verify_signature,
    verify_timestamp,
)

SECRET = "test_secret"
TIMESTAMP = 1234567890
PAYLOAD = b'{"amount":5000}'


def test_valid_signature():
    signature = generate_signature(
        SECRET, TIMESTAMP, PAYLOAD
    )

    assert verify_signature(
        SECRET, TIMESTAMP, PAYLOAD, signature
    )

def test_tampered_payload():
    signature = generate_signature(
        SECRET, TIMESTAMP, PAYLOAD
    )

    tampered_payload = b'{"amount":50000}'

    assert not verify_signature(
        SECRET, TIMESTAMP, tampered_payload, signature
    )

def test_wrong_secret():
    signature = generate_signature(
        SECRET, TIMESTAMP, PAYLOAD
    )

    assert not verify_signature(
        "wrong_secret", TIMESTAMP, PAYLOAD, signature
    )

def test_tampered_timestamp():
    signature = generate_signature(
        SECRET, TIMESTAMP, PAYLOAD
    )

    assert not verify_signature(
        SECRET, TIMESTAMP + 100, PAYLOAD, signature
    )

def test_valid_timestamp(monkeypatch):
    monkeypatch.setattr("time.time", lambda: TIMESTAMP)

    assert verify_timestamp(TIMESTAMP - 100)


def test_expired_timestamp(monkeypatch):
    monkeypatch.setattr("time.time", lambda: TIMESTAMP)

    assert not verify_timestamp(TIMESTAMP - 301)


def test_future_timestamp(monkeypatch):
    monkeypatch.setattr("time.time", lambda: TIMESTAMP)

    assert not verify_timestamp(TIMESTAMP + 301)


def test_timestamp_boundary(monkeypatch):
    monkeypatch.setattr("time.time", lambda: TIMESTAMP)

    assert verify_timestamp(TIMESTAMP - 300)
    assert verify_timestamp(TIMESTAMP + 300)