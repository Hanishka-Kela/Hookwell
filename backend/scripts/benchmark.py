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


def verify_ledger(engine, payloads):
    expected_amounts = {payload["event_id"]: payload["amount"] for payload in payloads}

    event_ids = list(expected_amounts)

    query = text("""
        SELECT
            e.event_id,
            e.status,
            COUNT(DISTINCT lt.id) AS transaction_count,
            COUNT(le.id) AS entry_count,

            COUNT(le.id) FILTER (
                WHERE le.direction = 'DEBIT'
            ) AS debit_count,

            COUNT(le.id) FILTER (
                WHERE le.direction = 'CREDIT'
            ) AS credit_count,

            COALESCE(SUM(le.amount) FILTER (
                WHERE le.direction = 'DEBIT'
            ), 0) AS debit_amount,

            COALESCE(SUM(le.amount) FILTER (
                WHERE le.direction = 'CREDIT'
            ), 0) AS credit_amount,

            COUNT(le.id) FILTER (
                WHERE le.direction = 'DEBIT'
                  AND le.account = 'cash'
            ) AS correct_debit_account,

            COUNT(le.id) FILTER (
                WHERE le.direction = 'CREDIT'
                  AND le.account = 'merchant_payable'
            ) AS correct_credit_account

        FROM events e

        LEFT JOIN ledger_transactions lt
            ON lt.event_id = e.id

        LEFT JOIN ledger_entries le
            ON le.transaction_id = lt.id

        WHERE e.provider = 'test_gateway'
          AND e.event_id = ANY(:event_ids)

        GROUP BY e.id, e.event_id, e.status
    """)

    with engine.connect() as connection:
        rows = connection.execute(
            query,
            {"event_ids": event_ids},
        ).all()

    stored_ids = {row.event_id for row in rows}
    missing_ids = set(event_ids) - stored_ids

    violations = []

    for row in rows:
        errors = []
        expected_amount = expected_amounts[row.event_id]

        if row.status != "PROCESSED":
            errors.append("Event not processed")

        if row.transaction_count != 1:
            errors.append("Incorrect transaction count")

        if row.entry_count != 2:
            errors.append("Incorrect ledger entry count")

        if row.debit_count != 1:
            errors.append("Incorrect debit count")

        if row.credit_count != 1:
            errors.append("Incorrect credit count")

        if row.debit_amount != row.credit_amount:
            errors.append("Unbalanced ledger")

        if row.debit_amount != expected_amount:
            errors.append("Incorrect debit amount")

        if row.credit_amount != expected_amount:
            errors.append("Incorrect credit amount")

        if row.correct_debit_account != 1:
            errors.append("Incorrect debit account")

        if row.correct_credit_account != 1:
            errors.append("Incorrect credit account")

        if errors:
            violations.append((row.event_id, errors))

    print("\n--- Ledger Verification ---")
    print(f"Expected events: {len(event_ids)}")
    print(f"Stored events: {len(stored_ids)}")
    print(f"Missing events: {len(missing_ids)}")

    print(
        "Ledger transactions:",
        sum(row.transaction_count for row in rows),
    )

    print(
        "Ledger entries:",
        sum(row.entry_count for row in rows),
    )

    print(f"Ledger violations: {len(violations)}")

    if missing_ids:
        print("\nSample missing event IDs:")
        for event_id in sorted(missing_ids)[:10]:
            print(event_id)

    if violations:
        print("\nSample ledger violations:")
        for event_id, errors in violations[:10]:
            print(f"{event_id}: {', '.join(errors)}")

    if missing_ids or violations:
        print("Ledger verification FAILED")
        return False

    print("Ledger verification PASSED")
    return True


def run_benchmark(engine, secret, count, concurrency):
    payloads = [
        create_payload(
            event_type="payment.captured",
            amount=50000,
        )
        for _ in range(count)
    ]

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
            for payload, result in zip(
                payloads,
                results,
                strict=True,
            )
            if result == "request_failed"
        }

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

        return None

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
            return None

        if statuses["PROCESSED"] == count:
            break

        if time.monotonic() >= deadline:
            print("Benchmark timed out")
            print(dict(statuses))
            return None

        time.sleep(0.1)

    end = time.perf_counter()

    total_time = end - start
    drain_time = end - ingestion_end

    latencies = [float(row.latency) * 1000 for row in rows]

    throughput = count / total_time
    p95 = percentile(latencies, 95)
    p99 = percentile(latencies, 99)

    print("\n--- Processing Results ---")
    print(f"Processed events: {count}")
    print(f"Total time: {total_time:.3f}s")
    print(f"Backlog drain time: {drain_time:.3f}s")

    print(f"End-to-end throughput: {throughput:.2f} events/sec")

    print("\n--- Receipt-to-Processed Latency ---")
    print(f"Minimum: {min(latencies):.2f} ms")
    print(f"Average: {sum(latencies) / count:.2f} ms")
    print(f"P50: {median(latencies):.2f} ms")
    print(f"P95: {p95:.2f} ms")
    print(f"P99: {p99:.2f} ms")
    print(f"Maximum: {max(latencies):.2f} ms")

    if not verify_ledger(engine, payloads):
        print("\nBenchmark failed: ledger verification failed")
        return None

    print("\nBenchmark completed successfully")

    return {
        "throughput": throughput,
        "ingestion_throughput": count / ingestion_time,
        "p95": p95,
        "p99": p99,
        "total_time": total_time,
    }


def print_summary(results):
    print("\n--- Benchmark Summary ---")

    print(f"{'Run':<6}{'Events/sec':>14}{'P95 (ms)':>14}{'P99 (ms)':>14}{'Time (s)':>12}")

    for index, result in enumerate(results, start=1):
        print(
            f"{index:<6}"
            f"{result['throughput']:>14.2f}"
            f"{result['p95']:>14.2f}"
            f"{result['p99']:>14.2f}"
            f"{result['total_time']:>12.3f}"
        )

    throughputs = [result["throughput"] for result in results]

    p95_values = [result["p95"] for result in results]

    print(f"\nSuccessful runs: {len(results)}")

    print(f"Median throughput: {median(throughputs):.2f} events/sec")

    print(f"Throughput range: {min(throughputs):.2f} - {max(throughputs):.2f} events/sec")

    print(f"Median run P95: {median(p95_values):.2f} ms")

    print(f"P95 range: {min(p95_values):.2f} - {max(p95_values):.2f} ms")

    print("All runs passed ledger verification")


def benchmark(count, concurrency, runs, cooldown):
    secret = os.environ["WEBHOOK_SECRET"]

    engine = create_engine(
        os.environ["DATABASE_URL"],
        pool_pre_ping=True,
    )

    results = []

    try:
        for run in range(1, runs + 1):
            print(f"\n========== RUN {run}/{runs} ==========")

            result = run_benchmark(
                engine,
                secret,
                count,
                concurrency,
            )

            if result is None:
                print(f"\nRun {run} failed")
                return False

            results.append(result)

            if run < runs:
                print(f"\nCooling down for {cooldown}s...")
                time.sleep(cooldown)

        print_summary(results)
        return True

    finally:
        engine.dispose()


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

    parser.add_argument(
        "--runs",
        type=int,
        default=1,
    )

    parser.add_argument(
        "--cooldown",
        type=float,
        default=5,
    )

    args = parser.parse_args()

    if min(args.count, args.concurrency, args.runs) < 1:
        parser.error("Count, concurrency and runs must be positive")

    if args.cooldown < 0:
        parser.error("Cooldown cannot be negative")

    if not os.environ.get("WEBHOOK_SECRET"):
        parser.error("WEBHOOK_SECRET is not set")

    if not os.environ.get("DATABASE_URL"):
        parser.error("DATABASE_URL is not set")

    success = benchmark(
        args.count,
        args.concurrency,
        args.runs,
        args.cooldown,
    )

    raise SystemExit(0 if success else 1)


if __name__ == "__main__":
    main()
