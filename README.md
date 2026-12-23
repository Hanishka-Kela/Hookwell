# Hookwell

An idempotent payment webhook processor built with FastAPI and PostgreSQL. Hookwell handles signed webhook delivery, durable event ingestion, concurrent background processing and atomic double-entry ledger posting without an external message broker.

**25,000 events verified | 573 events/sec median throughput | Zero ledger violations**

## Overview

Payment webhooks are not guaranteed to arrive exactly once. Providers may retry deliveries, workers may crash during processing, databases may become unavailable, and HTTP responses may be lost after successful database commits.

Hookwell explores how to handle these failures without losing acknowledged events under normal database durability assumptions or duplicating ledger postings for the same event.

PostgreSQL serves as both a durable event queue and a transactional ledger store. Incoming events are acknowledged only after being committed to the database, while independent background workers process them asynchronously.

The project focuses on backend reliability, concurrency, idempotency and transactional correctness.

## Features

- **Webhook authentication:** HMAC-SHA256 signature verification against raw request bytes with a five-minute timestamp tolerance.
- **Durable acknowledgement:** Events are committed to PostgreSQL before HTTP 200 is returned.
- **Event-level idempotency:** A composite uniqueness constraint on `(provider, event_id)` prevents duplicate event ingestion.
- **Concurrent processing:** Independent workers claim eligible events using `FOR UPDATE SKIP LOCKED`.
- **Atomic ledger posting:** Double-entry ledger postings and event completion are committed within the same database transaction.
- **Failure isolation:** Database savepoints allow partial processing operations to be rolled back without releasing the event claim.
- **Retry management:** Exponential backoff and terminal dead-event status.
- **Monitoring dashboard:** Browser-based interface for inspecting events, ledger transactions and system health.
- **Gateway simulator:** Simulates payments, refunds, duplicate deliveries and invalid requests.
- **Automated verification:** Unit tests, integration tests, performance benchmarks and GitHub Actions CI.

## Architecture

```mermaid
flowchart TD
    G[Payment Gateway Simulator] -->|Signed Webhook| A[FastAPI]
    D[Monitoring Dashboard] <-->|HTTP| A

    subgraph PostgreSQL
        E[(Events - Durable Queue)]
        L[(Ledger Transactions)]
        LE[(Ledger Entries)]
        L --> LE
    end

    A -->|Persist Event| E
    A -->|HTTP 200 After Commit| G

    E -->|FOR UPDATE SKIP LOCKED| W1[Worker 1]
    E -->|FOR UPDATE SKIP LOCKED| W2[Worker 2]
    E -->|FOR UPDATE SKIP LOCKED| W3[Worker 3]

    W1 --> T[Atomic Database Transaction]
    W2 --> T
    W3 --> T

    T -->|Post Ledger Entries| L
    T -->|Update Event Status| E
```

### Event Processing Lifecycle

1. The payment gateway sends a signed webhook.
2. FastAPI verifies the signature, timestamp and event structure.
3. The event is stored in PostgreSQL with a `PENDING` status.
4. The API acknowledges delivery after the database commit succeeds.
5. An available worker claims the event using a row-level lock.
6. The worker validates the payment details and creates the corresponding debit and credit entries.
7. Ledger postings and the `PROCESSED` status are committed atomically.
8. Recognized processing failures are rolled back and either scheduled for retry or marked `DEAD`.

### Event State Transitions

```mermaid
stateDiagram-v2
    [*] --> PENDING: Event committed
    PENDING --> PROCESSED: Successful transaction
    PENDING --> PENDING: Retryable failure
    PENDING --> PENDING: Worker crash and rollback
    PENDING --> DEAD: Permanent failure or retry limit
    PROCESSED --> [*]
    DEAD --> [*]
```

For database relationships, transaction boundaries, concurrency guarantees and engineering trade-offs, see [Architecture Documentation](docs/ARCHITECTURE.md).

## Why PostgreSQL Instead of a Message Broker?

Hookwell uses PostgreSQL as its durable event queue rather than introducing Redis, Celery or a separate messaging service.

Persisting an event in a database and publishing it to an external queue introduces a dual-write problem. A process can crash after committing the database transaction but before publishing the message, leaving an acknowledged event without a corresponding queued job.

Keeping the queue and ledger within PostgreSQL allows Hookwell to:

- Persist incoming events before acknowledging delivery.
- Claim events concurrently using database row locks.
- Commit ledger postings and event completion atomically.
- Recover pending events after worker crashes.
- Avoid coordinating consistency between separate database and messaging systems.

The trade-off is additional database workload, polling latency and potential contention between ingestion and processing transactions.

This architecture prioritizes transactional simplicity over independent scaling of storage and messaging infrastructure.

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python 3.12 |
| API | FastAPI |
| Database | PostgreSQL 17 |
| ORM | SQLAlchemy |
| Database driver | psycopg |
| Migrations | Alembic |
| Background processing | Python workers, PostgreSQL row locking |
| Frontend | HTML, CSS, Vanilla JavaScript |
| Containerization | Docker Compose |
| Dependency management | uv |
| Testing | pytest, HTTPX |
| Code quality | Ruff |
| CI | GitHub Actions |

## Getting Started

### Prerequisites

- Git
- Docker with Docker Compose
- uv for local development, testing and benchmark scripts

### 1. Clone the Repository

```bash
git clone https://github.com/Hanishka-Kela/Hookwell.git
cd Hookwell
```

### 2. Configure Environment Variables

```bash
cp .env.example .env
```

Set the following variables in `.env`:

```env
POSTGRES_PASSWORD=your_database_password
WEBHOOK_SECRET=your_webhook_secret
```

Generate a random secret using:

```bash
openssl rand -hex 32
```

Use strong, shell-safe values and never commit `.env` to version control.

### 3. Start the Application

```bash
docker compose config --quiet
docker compose build migrate
docker compose up -d
```

The Docker Compose stack includes:

| Service | Responsibility |
|---|---|
| PostgreSQL | Durable event storage and ledger |
| Migrate | Applies database migrations |
| API | Receives webhooks and serves the dashboard |
| Workers (3 replicas) | Process pending events asynchronously |

Verify the containers:

```bash
docker compose ps -a
```

Check application health:

```bash
curl http://127.0.0.1:8000/health
```

### 4. Access the Application

| Resource | URL |
|---|---|
| Dashboard | http://127.0.0.1:8000/ |
| Swagger API documentation | http://127.0.0.1:8000/docs |
| Health endpoint | http://127.0.0.1:8000/health |

The dashboard and simulator are intended for local development and are not authenticated production interfaces.

## Webhook Protocol

### Endpoint

`POST /webhooks`

### Request Headers

| Header | Description |
|---|---|
| `Content-Type` | `application/json` |
| `X-Hookwell-Timestamp` | Unix timestamp in seconds |
| `X-Hookwell-Signature` | Lowercase hexadecimal HMAC-SHA256 signature |

### Example Payload

```json
{
    "event_id": "evt_001",
    "event_type": "payment.captured",
    "payment_id": "pay_001",
    "amount": 50000,
    "currency": "INR"
}
```

Amounts are represented as integer paise. An amount of `50000` represents ₹500.

Supported event types:

- `payment.captured`
- `refund.processed`

The `event_id` and `event_type` fields are required for ingestion. The `payment_id` field is optional. Payment-specific validation, including amount, currency and supported event type, occurs asynchronously during processing.

### Signature Generation

Hookwell authenticates webhook requests using HMAC-SHA256 with a shared secret.

The signed message consists of the Unix timestamp, a literal period (`.`), and the original request body bytes.

```text
timestamp.raw_request_body
```

The signature is calculated as:

```text
hex(HMAC-SHA256(secret, timestamp + "." + raw_body))
```

The exact request body bytes used to generate the signature must be transmitted without modification. Reserializing the JSON after signing may invalidate the signature.

Hookwell uses constant-time signature comparison and accepts timestamps within 300 seconds of the server's current time, in either direction.

### Sending a Signed Webhook

```python
import hashlib
import hmac
import json
import os
import time
import uuid

import httpx

secret = os.environ["WEBHOOK_SECRET"]

payload = {
    "event_id": f"evt_{uuid.uuid4().hex}",
    "event_type": "payment.captured",
    "payment_id": f"pay_{uuid.uuid4().hex}",
    "amount": 50000,
    "currency": "INR",
}

raw_payload = json.dumps(payload).encode("utf-8")
timestamp = str(int(time.time()))

message = timestamp.encode("utf-8") + b"." + raw_payload

signature = hmac.new(
    secret.encode("utf-8"),
    message,
    hashlib.sha256,
).hexdigest()

headers = {
    "Content-Type": "application/json",
    "X-Hookwell-Timestamp": timestamp,
    "X-Hookwell-Signature": signature,
}

response = httpx.post(
    "http://127.0.0.1:8000/webhooks",
    content=raw_payload,
    headers=headers,
    timeout=10,
)

print(response.status_code)
print(response.json())
```

### HTTP Responses

| Status | Response or condition |
|---|---|
| 200 | `{"status": "accepted"}` — new event durably stored |
| 200 | `{"status": "duplicate"}` — event already exists |
| 400 | Missing, malformed or expired timestamp |
| 400 | Invalid JSON, payload structure or event identifiers |
| 401 | Missing, malformed or incorrect signature |
| 503 | Database storage failure or unavailable webhook verification configuration |

HTTP 200 acknowledges durable ingestion, not successful ledger processing. An accepted event may subsequently enter the `DEAD` state if payment-specific validation fails.

Duplicate deliveries are identified by the `(provider, event_id)` uniqueness constraint. Duplicate event IDs do not create additional ledger postings, even if the submitted payload differs from the original.

This protocol is specific to Hookwell's simulated gateway and is not an implementation of a commercial payment provider's webhook specification.

## Simulating Webhook Delivery

From the repository root:

```bash
cd backend
uv sync --locked

source ../.env
export WEBHOOK_SECRET
```

### Available Simulations

| Scenario | Command |
|---|---|
| Payment capture | `uv run python scripts/gateway_simulator.py payment` |
| Refund | `uv run python scripts/gateway_simulator.py refund` |
| Duplicate delivery | `uv run python scripts/gateway_simulator.py duplicate --count 10` |
| Invalid signature | `uv run python scripts/gateway_simulator.py invalid-signature` |
| Invalid amount | `uv run python scripts/gateway_simulator.py invalid-amount` |
| Concurrent payments | `uv run python scripts/gateway_simulator.py concurrent --count 100` |

The simulator uses a custom payment gateway protocol. Monetary amounts are represented as integer paise to avoid floating-point arithmetic errors.

No real money is transferred.

## Performance Benchmarks

Hookwell was benchmarked across five consecutive runs of 5,000 simulated payment capture events, with ledger correctness verified after every run.

The workload consisted exclusively of unpaced `payment.captured` events with unique event IDs, a fixed payment amount of 50,000 paise and 20 concurrent HTTP request threads.

Duplicate deliveries, refunds, invalid payloads and injected failures were not included in these performance benchmarks. Duplicate delivery and failure recovery were evaluated separately through integration tests and manual experiments.

### Test Environment

| Parameter | Configuration |
|---|---|
| Machine | MacBook Air, Apple M4 |
| CPU | 10 cores (4 performance, 6 efficiency) |
| System memory | 16 GB |
| Docker CPU allocation | 10 cores |
| Docker memory allocation | 11.67 GiB |
| Database | PostgreSQL 17 |
| Background workers | 3 |
| HTTP client concurrency | 20 |
| HTTP connection management | Shared connection pool |
| Events per run | 5,000 |
| Number of runs | 5 |
| Cooldown between runs | 5 seconds |
| Event type | `payment.captured` |
| Payment amount | 50,000 paise |
| Load pattern | Unpaced concurrent requests |
| Duplicate deliveries | None |
| Refund events | None |
| Injected failures | None |

### Results

| Run | Ingestion (events/s) | End-to-end (events/s) | P95 latency (ms) | P99 latency (ms) | Duration (s) |
|---|---:|---:|---:|---:|---:|
| 1 | 688.20 | 614.13 | 963.06 | 1009.68 | 8.142 |
| 2 | 700.79 | 633.71 | 1044.38 | 1056.26 | 7.890 |
| 3 | 662.15 | 573.31 | 1409.91 | 1422.75 | 8.721 |
| 4 | 674.04 | 491.57 | 2774.47 | 2789.66 | 10.172 |
| 5 | 693.65 | 537.46 | 3762.60 | 3770.89 | 9.303 |

### Aggregate Results

| Metric | Result |
|---|---:|
| Events submitted | 25,000 |
| Events accepted | 25,000 |
| Events processed | 25,000 |
| Median ingestion throughput | 688.20 events/s |
| Median end-to-end throughput | 573.31 events/s |
| End-to-end throughput range | 491.57–633.71 events/s |
| Median per-run P95 latency | 1409.91 ms |
| Per-run P95 latency range | 963.06–3762.60 ms |
| Ledger transactions verified | 25,000 |
| Ledger entries verified | 50,000 |
| Missing events | 0 |
| Ledger violations | 0 |
| Successful benchmark runs | 5/5 |

### Correctness Verification

After each benchmark, the verification script queries PostgreSQL using the exact event IDs generated for that run.

For every submitted payment event, it verifies that:

- The event exists in the database.
- The event reaches `PROCESSED`.
- Exactly one ledger transaction exists.
- Exactly two ledger entries exist.
- One entry is a debit and the other is a credit.
- Debit and credit amounts are equal.
- Both amounts match the original payment amount.
- The expected ledger accounts are used.

All five benchmark runs passed every verification check, with no missing events, duplicate ledger postings or unbalanced transactions.

These results establish ledger correctness for the tested unique-payment workload. They do not independently establish correctness under duplicate delivery, out-of-order delivery or injected failures at the same load.

The complete SQL verification query and benchmark implementation are available in [`backend/scripts/benchmark.py`](backend/scripts/benchmark.py).

### Measurement Methodology

**Ingestion throughput** measures accepted events divided by the elapsed time required to submit requests and receive their responses.

**End-to-end throughput** measures processed events divided by the elapsed time from the beginning of request submission until every event is observed in the `PROCESSED` state.

**Receipt-to-processed latency** is calculated using PostgreSQL timestamps:

```sql
EXTRACT(EPOCH FROM (processed_at - received_at)) * 1000
```

The result is expressed in milliseconds.

This measurement includes queue waiting and processing time but excludes the exact final commit duration.

Because requests are submitted concurrently without intentional pacing, P95 latency reflects backlog accumulation, worker polling delays and database processing time rather than isolated per-event execution time. Queue waiting and execution time have not been independently instrumented.

The reported median P95 is the median of the five individual run-level P95 values, not a pooled percentile across all 25,000 events.

Ledger verification runs outside the timed benchmark.

### Reproduce the Benchmark

Ensure the application and all three workers are running:

```bash
docker compose up -d --scale worker=3
docker compose ps
```

From `backend`:

```bash
uv sync --locked

source ../.env
export WEBHOOK_SECRET

export DATABASE_URL="postgresql+psycopg://hookwell:${POSTGRES_PASSWORD}@127.0.0.1:5432/hookwell"
```

Run a small verification benchmark:

```bash
uv run python scripts/benchmark.py \
    --count 100 \
    --concurrency 20
```

Run the complete benchmark:

```bash
uv run python scripts/benchmark.py \
    --count 5000 \
    --concurrency 20 \
    --runs 5 \
    --cooldown 5
```

Each run generates unique event IDs, verifies ledger correctness and reports throughput and latency statistics.

Benchmark events remain in the local application database, so database records accumulate across runs.

### Performance Observations

Ingestion throughput remained relatively stable across the five runs, while end-to-end throughput varied and tail latency increased.

P95 latency increased from approximately 963 ms to 3,763 ms between the first and fifth runs.

The database was not reset between runs. Potential contributing factors include database growth, transaction contention, worker polling behaviour and resource constraints. The root cause has not yet been isolated.

These measurements represent short-duration local benchmarks, not sustained production capacity or service-level guarantees.

## Failure Handling and Recovery

### Transaction Boundaries and Savepoints

Each worker processes an event within an outer PostgreSQL transaction.

After claiming an eligible event using `FOR UPDATE SKIP LOCKED`, the worker creates a nested transaction using a database savepoint.

The savepoint protects the processing operation, including:

- Creating the ledger transaction.
- Inserting debit and credit entries.
- Updating the event status to `PROCESSED`.
- Setting the processing timestamp.

If processing succeeds, the nested transaction completes and the outer transaction commits the ledger postings and event completion atomically.

If a recognized processing error occurs, the worker rolls back to the savepoint. This discards partial ledger writes and completion-related changes while retaining the event lock acquired before the savepoint.

The outer transaction can then persist retry metadata or mark the event as `DEAD`.

```mermaid
flowchart TD
    A[Begin outer transaction] --> B[Claim event and acquire row lock]
    B --> C[Create savepoint]
    C --> D[Post ledger entries and update event status]
    D --> E{Processing outcome}
    E -->|Success| F[Release savepoint]
    E -->|Recognized failure| G[Rollback to savepoint]
    G --> H[Record retry metadata or DEAD status]
    F --> I[Commit outer transaction]
    H --> I
    E -->|Unexpected exception| J[Rollback outer transaction]
    J --> K[Event available for reprocessing]
```

Rolling back the entire transaction before recording failure metadata would release the event lock. Another worker could claim the same event before the failure metadata is recorded.

Savepoints avoid this gap by allowing the failed processing operation to be rolled back while retaining the original event claim.

A savepoint does not independently commit data. Durability is established only when the outer transaction successfully commits.

If a worker crashes before the outer commit, the entire uncommitted transaction is rolled back and the event remains available for subsequent processing.

### Retry Policy

Retryable processing failures increment the event's failure counter and schedule the next attempt using exponential backoff.

The retry mechanism starts with a five-second delay, increasing exponentially with subsequent failures. Events reaching the configured maximum of five processing failures are marked `DEAD`.

Permanent processing errors, such as invalid payment amounts or unsupported currencies, transition directly to `DEAD`.

Retryable processing behaviour is covered by tests using injected failures. Database connectivity failures are handled separately by the worker loop.

### Verified Failure Scenarios

Hookwell has been manually exercised against the following scenarios:

| Scenario | Observed Behaviour |
|---|---|
| Concurrent duplicate deliveries | One event accepted, nine duplicate deliveries acknowledged |
| Invalid webhook signature | Request rejected with HTTP 401 |
| Invalid payment amount | Event marked `DEAD` without ledger posting |
| Worker downtime | 100 incoming events persisted and processed after workers restarted |
| PostgreSQL outage | API returned HTTP 503 when events could not be stored |
| PostgreSQL recovery | API and workers resumed operation after database restart |
| Worker-process crash before commit | Uncommitted ledger writes rolled back and the event remained available for reprocessing |

The worker-process crash experiment was performed after ledger insertion but before transaction commit. It demonstrated rollback of uncommitted ledger writes and subsequent successful processing of the same event.

Worker-container termination during sustained benchmark load has not yet been evaluated.

These experiments validate specific failure scenarios rather than providing a general high-availability guarantee.

## Testing

The test suite covers:

- Webhook signature and timestamp verification.
- Request validation and duplicate delivery handling.
- Database constraints and event status consistency.
- Concurrent event claiming and row locking.
- Retry scheduling and terminal failure handling.
- Payment and refund ledger posting.
- Transaction rollback and savepoint behaviour.
- Worker shutdown and database error handling.

### Create a Test Database

Create a dedicated local test database once:

```bash
docker compose exec postgres createdb -U hookwell hookwell_test
```

### Run Tests

From `backend`:

```bash
uv sync --locked

source ../.env

export DATABASE_URL="postgresql+psycopg://hookwell:${POSTGRES_PASSWORD}@127.0.0.1:5432/hookwell_test"

uv run alembic upgrade head
uv run pytest
```

**Warning:** Integration test fixtures truncate database tables. Never configure the test suite to use a database containing important data.

### Code Quality

```bash
uv run ruff check .
uv run ruff format --check .
```

## Continuous Integration

GitHub Actions automates the project's validation pipeline, including:

- Dependency installation.
- Ruff linting and formatting checks.
- PostgreSQL database setup.
- Alembic migration execution.
- Automated tests.
- Docker image build verification.

## Project Structure

```text
Hookwell/
├── .github/
│   └── workflows/
├── backend/
│   ├── alembic/
│   ├── app/
│   │   ├── models/
│   │   ├── routes/
│   │   ├── security/
│   │   ├── services/
│   │   ├── db.py
│   │   ├── main.py
│   │   └── worker.py
│   ├── scripts/
│   │   ├── benchmark.py
│   │   ├── crash_worker.py
│   │   └── gateway_simulator.py
│   ├── tests/
│   ├── Dockerfile
│   ├── alembic.ini
│   ├── pyproject.toml
│   └── uv.lock
├── frontend/
├── docs/
│   └── ARCHITECTURE.md
├── .env.example
├── compose.yaml
└── README.md
```

## Scope and Limitations

Hookwell is a backend engineering project that demonstrates reliable webhook processing and transactional correctness. It is not a production payment gateway.

### Payment Processing

- Integration with a simulated gateway rather than a commercial payment provider.
- INR-only processing with two fixed ledger accounts.
- Event-level deduplication, not payment-level deduplication across distinct event IDs.
- Duplicate event IDs with conflicting payloads are acknowledged without payload comparison or conflict reporting.
- Refunds are processed independently of their original payment captures.
- No enforcement of cumulative refund limits or payment-level reconciliation.

### Event Ordering

- Out-of-order event delivery is not explicitly handled or tested.
- Workers claim eligible events based on retry eligibility rather than enforcing payment lifecycle ordering.
- Capture-before-refund ordering is not guaranteed.
- Concurrent processing does not guarantee global event execution order.

### Reliability and Infrastructure

- Polling-based workers introduce queue waiting latency.
- A single PostgreSQL instance is used without high-availability replication.
- No guarantee against acknowledged-event loss following catastrophic database or storage failure.
- No sustained-load or distributed deployment performance guarantees.
- Worker-container termination during active benchmark workloads remains untested.
- Increasing tail latency across repeated benchmark runs remains under investigation.

### Security

- No production authentication or authorization for the monitoring dashboard.
- No production-grade rate limiting or request body size enforcement.
- Dashboard and simulator endpoints are intended for local development only.

## Future Improvements

- Investigate increasing tail latency and database contention under repeated workloads.
- Compare throughput and latency across different worker counts.
- Instrument queue waiting time separately from worker execution time.
- Test worker-container termination during active benchmark workloads.
- Handle out-of-order payment events and enforce payment lifecycle invariants.
- Introduce operational metrics and structured monitoring.
- Add authenticated dashboard access and controlled dead-event replay.

## Stopping the Application

```bash
docker compose down
```

The PostgreSQL volume persists across container restarts.

Avoid running `docker compose down -v` unless you intentionally want to delete all stored events and ledger data.
