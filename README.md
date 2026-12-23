# Hookwell

An idempotent payment webhook processor built with FastAPI and PostgreSQL. Hookwell handles signed webhook delivery, durable event ingestion, concurrent background processing and atomic double-entry ledger posting without an external message broker.

**25,000 events verified · 573 events/sec median throughput · Zero ledger violations**

## Overview

Payment webhooks are not guaranteed to arrive exactly once. Providers may retry deliveries, workers may crash during processing, databases may become unavailable, and HTTP responses may be lost after successful commits.

Hookwell addresses these challenges by using PostgreSQL as both a durable event queue and a transactional ledger store. Events are acknowledged only after they are committed to the database, while independent workers process them asynchronously.

The project focuses on backend reliability, concurrency, idempotency and transactional correctness.

![Hookwell dashboard overview showing event counts, processing status, and system health](docs/screenshots/overview.png)

## Features

- **Secure webhook ingestion:** HMAC-SHA256 signature verification against raw request bytes with a five-minute timestamp tolerance.
- **Durable acknowledgement:** Returns HTTP 200 only after the event has been committed to PostgreSQL.
- **Event-level idempotency:** Composite uniqueness constraint on `(provider, event_id)` prevents duplicate event ingestion.
- **Concurrent processing:** Independent workers claim eligible events using `FOR UPDATE SKIP LOCKED`.
- **Atomic ledger posting:** Ledger entries and event completion are committed within the same database transaction.
- **Failure recovery:** Transaction rollback and savepoints prevent partially committed ledger postings.
- **Retry management:** Exponential backoff and terminal dead-event status for failed events.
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
6. The worker creates the corresponding debit and credit entries.
7. Ledger postings and the `PROCESSED` status are committed atomically.
8. Processing failures are rolled back and either scheduled for retry or marked `DEAD`.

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

Persisting an event in a database and publishing it to an external queue introduces a dual-write problem: a process can crash after committing the database transaction but before publishing the message.

Keeping the queue and ledger within PostgreSQL allows Hookwell to:

- Persist incoming events before acknowledging delivery.
- Claim events concurrently using database row locks.
- Commit ledger postings and event completion atomically.
- Recover pending events after worker crashes.
- Avoid maintaining consistency between separate storage and messaging systems.

The trade-off is additional database workload, polling latency and potential contention as ingestion and processing workloads increase.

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

The simulator uses a custom payment gateway protocol. All monetary amounts are represented as integer paise to avoid floating-point arithmetic errors. No real money is transferred.

## Performance Benchmarks

Hookwell was benchmarked across five consecutive runs of 5,000 simulated payment events, with ledger correctness verified after every run.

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
| Load pattern | Unpaced concurrent requests |

### Results

| Run | Ingestion (events/s) | End-to-end (events/s) | P95 latency (ms) | Duration (s) |
|---|---:|---:|---:|---:|
| 1 | 688.20 | 614.13 | 963.06 | 8.142 |
| 2 | 700.79 | 633.71 | 1044.38 | 7.890 |
| 3 | 662.15 | 573.31 | 1409.91 | 8.721 |
| 4 | 674.04 | 491.57 | 2774.47 | 10.172 |
| 5 | 693.65 | 537.46 | 3762.60 | 9.303 |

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
- The correct ledger accounts are used.

All five benchmark runs passed every verification check, with no missing events, duplicate ledger postings or unbalanced transactions.

The verification implementation is available in [`backend/scripts/benchmark.py`](backend/scripts/benchmark.py).

### Measurement Methodology

**Ingestion throughput** measures accepted events divided by the elapsed time required to submit requests and receive their responses.

**End-to-end throughput** measures processed events divided by the elapsed time from the beginning of request submission until every event is observed in the `PROCESSED` state.

**Receipt-to-processed latency** is calculated using PostgreSQL timestamps:

```sql
EXTRACT(EPOCH FROM (processed_at - received_at)) * 1000
```

This includes queue waiting and processing time but excludes the exact final commit duration.

Ledger verification runs outside the timed benchmark.

### Reproduce the Benchmark

Ensure the application and all three workers are running:

```bash
docker compose up -d --scale worker=3
```

From `backend`:

```bash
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

### Performance Observations

Ingestion throughput remained relatively stable across the five runs, while end-to-end throughput decreased and tail latency increased.

P95 latency increased from approximately 963 ms to 3,763 ms between the first and fifth runs.

The database was not reset between runs, and the root cause of the increasing latency has not yet been isolated.

These measurements represent short-duration local benchmarks, not sustained production capacity or service-level guarantees.

## Failure Handling and Recovery

Hookwell has been manually exercised against the following failure scenarios:

| Scenario | Observed Behaviour |
|---|---|
| Concurrent duplicate deliveries | One event accepted, nine duplicate deliveries acknowledged |
| Invalid webhook signature | Request rejected with HTTP 401 |
| Invalid payment amount | Event marked `DEAD` without ledger posting |
| Worker downtime | 100 incoming events persisted and processed after workers restarted |
| PostgreSQL outage | API returned HTTP 503 when events could not be stored |
| PostgreSQL recovery | API and workers resumed operation after database restart |
| Worker-process crash before commit | Uncommitted ledger writes rolled back and the event remained available for reprocessing |

The worker-process crash experiment was performed after ledger insertion but before transaction commit. It demonstrated transaction rollback and subsequent successful processing of the same event.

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

Current limitations include:

- Integration with a simulated payment gateway rather than a real payment provider.
- Event-level deduplication, not payment-level deduplication across distinct event IDs.
- INR-only processing with two fixed ledger accounts.
- No reconciliation between refunds and their original payment captures.
- Polling-based workers that introduce queue waiting latency.
- A single PostgreSQL instance without high-availability replication.
- No production authentication or authorization for the monitoring dashboard.
- No sustained-load or distributed deployment performance guarantees.

## Future Improvements

- Investigate tail latency and database contention under repeated workloads.
- Compare throughput and latency across different worker counts.
- Test worker-container termination during active benchmark workloads.
- Introduce operational metrics and structured monitoring.
- Add authenticated dashboard access and controlled dead-event replay.

## Stopping the Application

```bash
docker compose down
```

The PostgreSQL volume persists across container restarts.

Avoid running `docker compose down -v` unless you intentionally want to delete all stored events and ledger data.
