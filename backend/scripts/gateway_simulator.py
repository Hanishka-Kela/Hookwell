import argparse
import hashlib
import hmac
import json
import os
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx

WEBHOOK_URL = "http://127.0.0.1:8000/webhooks"


def create_payload(event_type="payment.captured", amount=50000):
    return {
        "event_id": f"evt_{uuid.uuid4().hex}",
        "event_type": event_type,
        "payment_id": f"pay_{uuid.uuid4().hex}",
        "amount": amount,
        "currency": "INR",
    }


def create_headers(raw_payload, secret):
    timestamp = str(int(time.time()))

    message = timestamp.encode() + b"." + raw_payload

    signature = hmac.new(
        key=secret.encode(),
        msg=message,
        digestmod=hashlib.sha256,
    ).hexdigest()

    return {
        "Content-Type": "application/json",
        "X-Hookwell-Timestamp": timestamp,
        "X-Hookwell-Signature": signature,
    }


def create_client(concurrency=20):
    return httpx.Client(
        limits=httpx.Limits(
            max_connections=concurrency,
            max_keepalive_connections=concurrency,
        ),
        timeout=10,
        trust_env=False,
    )


def send_webhook(payload, secret, client=None, verbose=True):
    raw_payload = json.dumps(payload).encode()
    headers = create_headers(raw_payload, secret)

    try:
        if client is None:
            with create_client(1) as temporary_client:
                response = temporary_client.post(
                    WEBHOOK_URL,
                    content=raw_payload,
                    headers=headers,
                )
        else:
            response = client.post(
                WEBHOOK_URL,
                content=raw_payload,
                headers=headers,
            )

        if verbose or response.status_code != 200:
            print(f"{payload['event_id']} | HTTP {response.status_code} | {response.text}")

        if response.status_code == 200:
            return response.json()["status"]

        return f"HTTP {response.status_code}"

    except httpx.RequestError as exc:
        print(f"{payload['event_id']} | {type(exc).__name__}: {exc}")

        return "request_failed"


def simulate_payment(secret):
    send_webhook(create_payload(), secret)


def simulate_refund(secret):
    payload = create_payload(
        event_type="refund.processed",
        amount=20000,
    )

    send_webhook(payload, secret)


def simulate_duplicates(secret, count):
    payload = create_payload()

    with create_client(10) as client:
        with ThreadPoolExecutor(max_workers=10) as executor:
            results = list(
                executor.map(
                    lambda _: send_webhook(payload, secret, client),
                    range(count),
                )
            )

    print("\nResults:", dict(Counter(results)))


def simulate_invalid_signature(secret):
    send_webhook(
        create_payload(),
        secret + "_invalid",
    )


def simulate_invalid_amount(secret):
    send_webhook(
        create_payload(amount=-500),
        secret,
    )


def simulate_concurrent_payments(secret, count):
    payloads = [create_payload() for _ in range(count)]

    start = time.perf_counter()

    with create_client(20) as client:
        with ThreadPoolExecutor(max_workers=20) as executor:
            results = list(
                executor.map(
                    lambda payload: send_webhook(
                        payload,
                        secret,
                        client,
                        verbose=False,
                    ),
                    payloads,
                )
            )

    elapsed = time.perf_counter() - start
    responses = Counter(results)

    print("\n--- Results ---")
    print("Total requests:", count)
    print("Responses:", dict(responses))
    print(f"Elapsed time: {elapsed:.2f} seconds")
    print(f"Requests/sec: {count / elapsed:.2f}")
    print(f"Accepted/sec: {responses['accepted'] / elapsed:.2f}")


def main():
    parser = argparse.ArgumentParser(description="Hookwell payment gateway simulator")

    parser.add_argument(
        "mode",
        choices=[
            "payment",
            "refund",
            "duplicate",
            "invalid-signature",
            "invalid-amount",
            "concurrent",
        ],
    )

    parser.add_argument(
        "--count",
        type=int,
        default=10,
    )

    args = parser.parse_args()

    if args.count < 1:
        parser.error("--count must be positive")

    secret = os.environ.get("WEBHOOK_SECRET")

    if not secret:
        parser.error("WEBHOOK_SECRET is not set")

    if args.mode == "payment":
        simulate_payment(secret)

    elif args.mode == "refund":
        simulate_refund(secret)

    elif args.mode == "duplicate":
        simulate_duplicates(secret, args.count)

    elif args.mode == "invalid-signature":
        simulate_invalid_signature(secret)

    elif args.mode == "invalid-amount":
        simulate_invalid_amount(secret)

    elif args.mode == "concurrent":
        simulate_concurrent_payments(secret, args.count)


if __name__ == "__main__":
    main()
