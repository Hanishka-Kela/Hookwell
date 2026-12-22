import argparse
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median

from gateway_simulator import (
    create_client,
    create_payload,
    send_webhook,
)
from sqlalchemy import create_engine, text


def percentile(values, p):
    values = sorted(values)

    index = (len(values) - 1) * p / 100

    lower = int(index)
    upper = min(lower + 1, len(values) - 1)

    return values[lower] + (values[upper] - values[lower]) * (index - lower)


def benchmark(count, concurrency):
    secret = os.environ["WEBHOOK_SECRET"]

    engine = create_engine(
        os.environ["DATABASE_URL"],
        pool_pre_ping=True,
    )

    try:
        return run_benchmark(
            engine,
            secret,
            count,
            concurrency,
        )
    finally:
        engine.dispose()


def run_benchmark(engine, secret, count, concurrency):
    payloads = [create_payload() for _ in range(count)]

    event_ids = [payload["event_id"] for payload in payloads]

    print("\n--- Hookwell Benchmark ---")
    print(f"Total events: {count}")
    print(f"Client concurrency: {concurrency}")

    with create_client(concurrency) as client:
        start = time.perf_counter()

        with ThreadPoolExecutor(max_workers=concurrency) as executor:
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

        ingestion_end = time.perf_counter()

    ingestion_time = ingestion_end - start
    responses = Counter(results)

    print("\n--- Ingestion Results ---")
    print("Responses:", dict(responses))
    print(f"Ingestion time: {ingestion_time:.3f}s")

    print(f"Requests/sec: {count / ingestion_time:.2f}")

    print(f"Accepted/sec: {responses['accepted'] / ingestion_time:.2f}")

    print(f"Acceptance rate: {responses['accepted'] / count * 100:.2f}%")

    query = text("""
        SELECT
            event_id,
            status,
            EXTRACT(
                EPOCH FROM (processed_at - received_at)
            ) AS latency
        FROM events
        WHERE provider = 'test_gateway'
          AND event_id = ANY(:event_ids)
    """)

    if responses["accepted"] != count:
        print("\nBenchmark failed: not all requests accepted")

        with engine.connect() as connection:
            rows = connection.execute(
                query,
                {"event_ids": event_ids},
            ).all()

        stored_ids = {row.event_id for row in rows}

        failed_ids = {
            payload["event_id"]
            for payload, result in zip(payloads, results, strict=True)
            if result == "request_failed"
        }

        print("\n--- Database Verification ---")
        print(f"Events sent: {count}")
        print(f"Events stored: {len(stored_ids)}")
        print(f"Events not found: {count - len(stored_ids)}")

        print(
            "Connection failures with stored events:",
            len(failed_ids & stored_ids),
        )

        print(
            "Connection failures without stored events:",
            len(failed_ids - stored_ids),
        )

        return False

    print("\nWaiting for workers...")

    deadline = time.monotonic() + 300

    while True:
        with engine.connect() as connection:
            rows = connection.execute(
                query,
                {"event_ids": event_ids},
            ).all()

        statuses = Counter(row.status for row in rows)

        if statuses["DEAD"]:
            print("Benchmark failed: dead events detected")
            print(dict(statuses))

            return False

        if statuses["PROCESSED"] == count:
            break

        if time.monotonic() >= deadline:
            print("Benchmark timed out")
            print(dict(statuses))

            return False

        time.sleep(0.1)

    end = time.perf_counter()

    total_time = end - start
    drain_time = end - ingestion_end

    latencies = [float(row.latency) * 1000 for row in rows]

    print("\n--- Processing Results ---")
    print(f"Processed events: {count}")
    print(f"Total time: {total_time:.3f}s")
    print(f"Backlog drain time: {drain_time:.3f}s")

    print(f"End-to-end throughput: {count / total_time:.2f} events/sec")

    print("\n--- Processing Latency ---")
    print(f"Minimum: {min(latencies):.2f} ms")
    print(f"Average: {sum(latencies) / count:.2f} ms")
    print(f"P50: {median(latencies):.2f} ms")
    print(f"P95: {percentile(latencies, 95):.2f} ms")
    print(f"P99: {percentile(latencies, 99):.2f} ms")
    print(f"Maximum: {max(latencies):.2f} ms")

    print("\nBenchmark completed successfully")

    return True


def main():
    parser = argparse.ArgumentParser(description="Hookwell end-to-end benchmark")

    parser.add_argument(
        "--count",
        type=int,
        default=100,
    )

    parser.add_argument(
        "--concurrency",
        type=int,
        default=20,
    )

    args = parser.parse_args()

    if args.count < 1 or args.concurrency < 1:
        parser.error("Count and concurrency must be positive")

    if not os.environ.get("WEBHOOK_SECRET"):
        parser.error("WEBHOOK_SECRET is not set")

    if not os.environ.get("DATABASE_URL"):
        parser.error("DATABASE_URL is not set")

    success = benchmark(
        args.count,
        args.concurrency,
    )

    raise SystemExit(0 if success else 1)


if __name__ == "__main__":
    main()
