import argparse
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median

from gateway_simulator import create_payload, send_webhook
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

    payloads = [create_payload() for _ in range(count)]

    event_ids = [payload["event_id"] for payload in payloads]

    print(f"\nSending {count} payments...")
    print(f"Client concurrency: {concurrency}")

    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        results = list(
            executor.map(
                lambda payload: send_webhook(payload, secret),
                payloads,
            )
        )

    ingestion_end = time.perf_counter()
    ingestion_time = ingestion_end - start

    responses = Counter(results)

    print("\n--- Ingestion Results ---")
    print("Responses:", dict(responses))
    print(f"Ingestion time: {ingestion_time:.3f}s")
    print(f"Accepted/sec: {responses['accepted'] / ingestion_time:.2f}")

    if responses["accepted"] != count:
        print("Benchmark failed: not all events accepted")
        return

    print("\nWaiting for workers...")

    query = text("""
        SELECT
            status,
            EXTRACT(
                EPOCH FROM (processed_at - received_at)
            ) AS latency
        FROM events
        WHERE provider = 'test_gateway'
          AND event_id = ANY(:event_ids)
    """)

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
            return

        if statuses["PROCESSED"] == count:
            break

        if time.monotonic() >= deadline:
            print("Benchmark timed out")
            print(dict(statuses))
            return

        time.sleep(0.1)

    end = time.perf_counter()

    total_time = end - start
    drain_time = end - ingestion_end

    latencies = [float(row.latency) * 1000 for row in rows]

    print("\n--- Processing Results ---")
    print(f"Processed events: {count}")
    print(f"Total time: {total_time:.3f}s")
    print(f"Backlog drain time: {drain_time:.3f}s")
    print(f"End-to-end throughput: {count / total_time:.2f}/s")

    print("\n--- Processing Latency ---")
    print(f"Minimum: {min(latencies):.2f} ms")
    print(f"Average: {sum(latencies) / count:.2f} ms")
    print(f"P50: {median(latencies):.2f} ms")
    print(f"P95: {percentile(latencies, 95):.2f} ms")
    print(f"P99: {percentile(latencies, 99):.2f} ms")
    print(f"Maximum: {max(latencies):.2f} ms")

    engine.dispose()


def main():
    parser = argparse.ArgumentParser()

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

    benchmark(args.count, args.concurrency)


if __name__ == "__main__":
    main()
