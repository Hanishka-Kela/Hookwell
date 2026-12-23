# Hookwell

An idempotent payment webhook processor built with FastAPI and PostgreSQL. Hookwell handles signed webhook delivery, durable event ingestion, concurrent background processing and atomic double-entry ledger posting without an external message broker.

**25,000 events verified · 573 events/sec median throughput · Zero ledger violations in five payment-capture benchmarks**

## Overview

Payment webhooks are not guaranteed to arrive exactly once. Providers may retry deliveries, workers may crash, databases may become unavailable, and HTTP responses may be lost after successful commits.

Hookwell uses PostgreSQL as both a durable event queue and a transactional ledger store. Events are acknowledged after durable ingestion, while independent workers process them asynchronously. The project focuses on backend reliability, concurrency, idempotency and transactional correctness.

![Hookwell dashboard overview showing event counts, processing status and system health](docs/screenshots/overview.png)

## Features

- HMAC-SHA256 verification against raw request bytes with a five-minute timestamp tolerance.
- Commit-before-acknowledgement for new events and database-enforced deduplication using `(provider, event_id)`.
- Concurrent event claiming using `FOR UPDATE SKIP LOCKED` without an external message broker.
- Atomic double-entry ledger posting and event completion.
- Savepoint-based recovery from recognized processing failures, exponential retry backoff and terminal dead-event status.
- Monitoring dashboard, database health endpoint and simulated payment gateway.
- Docker Compose infrastructure, Alembic migrations, automated tests and GitHub Actions CI.

## Architecture

```mermaid
flowchart TD
    G[Payment Gateway Simulator] -->|Signed webhook| A[FastAPI]
    D[Monitoring Dashboard] <-->|HTTP| A
    subgraph DB[PostgreSQL]
        E[(Events - Durable Queue)]
        L[(Ledger Transactions)]
        LE[(Ledger Entries)]
        L --> LE
    end
    A -->|Persist event| E
    A -->|HTTP 200 after durable ingestion| G
    E -->|FOR UPDATE SKIP LOCKED| W[Three independent workers]
    W -->|Atomic transaction| L
    W -->|Status update in same transaction| E
```

### Event Processing Lifecycle

1. The gateway sends a signed webhook.
2. FastAPI validates the signature, timestamp and event structure.
3. A new event is committed to PostgreSQL with status `PENDING`; duplicate deliveries do not create another event.
4. The API acknowledges durable ingestion with HTTP 200.
5. A worker claims an eligible event using a row-level lock.
6. The worker creates the corresponding debit and credit entries.
7. Ledger postings and the `PROCESSED` status commit atomically.
8. Recognized processing failures roll back partial writes and either schedule a retry or mark the event `DEAD`.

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

See [Architecture Documentation](docs/ARCHITECTURE.md) for database relationships, transaction boundaries and engineering trade-offs.

### Why PostgreSQL Instead of a Message Broker?

Writing an event to a database and publishing it to an external queue as separate operations introduces a dual-write failure window: a process can crash after the database commit but before publishing the message.

Hookwell avoids this particular failure window by using the persisted event itself as the queued job. Workers claim events using row locks and commit ledger postings and event completion in the same database transaction. Pending events remain available after a worker crash under normal database durability assumptions.

This design avoids an additional messaging service but introduces polling latency, database workload and potential contention between ingestion and processing. External brokers with transactional outbox patterns are valid alternatives for other workloads.

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python 3.12 |
| API | FastAPI |
| Database | PostgreSQL 17 |
| ORM and driver | SQLAlchemy, psycopg |
| Migrations | Alembic |
| Background processing | Python workers, PostgreSQL row locking |
| Frontend | HTML, CSS, vanilla JavaScript |
| Infrastructure | Docker Compose |
| Dependency management | uv |
| Testing | pytest, HTTPX |
| Code quality | Ruff |
| CI | GitHub Actions |

## Getting Started

Prerequisites: Git, Docker with Compose, and uv for local scripts and tests.

### 1. Clone the repository

```bash
git clone https://github.com/Hanishka-Kela/Hookwell.git
cd Hookwell
cp .env.example .env
```

### 2. Configure environment variables

Set the following variables in `.env`:

```env
POSTGRES_PASSWORD=your_database_password
WEBHOOK_SECRET=your_webhook_secret
```

Generate random hexadecimal values using `openssl rand -hex 32`. Use strong, shell-safe values (a hexadecimal database password also avoids URL-encoding issues in the commands below). Never commit `.env`.

### 3. Start the application

```bash
docker compose config --quiet
docker compose build migrate
docker compose up -d --scale worker=3
docker compose ps -a
curl http://127.0.0.1:8000/health
```

| Service | Responsibility |
|---|---|
| PostgreSQL | Durable event storage and ledger |
| Migrate | Applies database migrations |
| API | Receives webhooks and serves the dashboard |
| Workers (3 replicas) | Process pending events asynchronously |

### 4. Access the application

| Resource | URL |
|---|---|
| Dashboard | http://127.0.0.1:8000/ |
| Swagger API documentation | http://127.0.0.1:8000/docs |
| Health endpoint | http://127.0.0.1:8000/health |

The dashboard and simulator are local development interfaces, not authenticated production services.

## Webhook Protocol

### Endpoint and headers

`POST /webhooks`

| Header | Description |
|---|---|
| `Content-Type` | `application/json` (recommended for JSON requests) |
| `X-Hookwell-Timestamp` | Unix timestamp in seconds, in canonical decimal form |
| `X-Hookwell-Signature` | Lowercase hexadecimal HMAC-SHA256 signature |

### Example payload

```json
{
    "event_id": "evt_001",
    "event_type": "payment.captured",
    "payment_id": "pay_001",
    "amount": 50000,
    "currency": "INR"
}
```

The receiver requires nonempty string event IDs and event types. The payment ID is optional; when supplied it must be a nonempty string or null. Workers support `payment.captured` and `refund.processed` with positive integer amounts in INR paise (50,000 paise equals ₹500). Payment-specific validation occurs asynchronously.

### Signing and sending a request

The signed message is the timestamp encoded as UTF-8, followed by a literal period and the exact raw request body bytes:

```text
timestamp.raw_request_body
```

The signature is the lowercase hexadecimal HMAC-SHA256 digest of that message using the shared secret. Hookwell compares signatures in constant time and accepts timestamps within 300 seconds of server time in either direction.

With the local stack running, install the backend dependencies with `uv sync --locked` from `backend`, source `../.env`, and export `WEBHOOK_SECRET`. The following Python example uses HTTPX to send a signed request:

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
    secret.encode("utf-8"), message, hashlib.sha256
).hexdigest()

response = httpx.post(
    "http://127.0.0.1:8000/webhooks",
    content=raw_payload,
    headers={
        "Content-Type": "application/json",
        "X-Hookwell-Timestamp": timestamp,
        "X-Hookwell-Signature": signature,
    },
    timeout=10,
)
print(response.status_code, response.text)
```

Send the exact bytes used to generate the signature. Reserializing JSON after signing can invalidate the signature.

### HTTP responses

| Status | Response or condition |
|---|---|
| 200 | `{"status": "accepted"}` — new event durably stored |
| 200 | `{"status": "duplicate"}` — event already exists |
| 400 | Missing, malformed or expired timestamp |
| 400 | Invalid JSON, payload structure or event identifiers |
| 401 | Missing, malformed or incorrect signature |
| 503 | Database storage failure or unavailable verification configuration |

HTTP 200 acknowledges durable ingestion, not successful ledger processing. An accepted event can subsequently become `DEAD` if worker validation fails. Duplicate deliveries are identified by `(provider, event_id)`; conflicting payloads with the same key are not compared and do not create another posting.

This is a custom simulated gateway protocol, not a commercial payment provider integration.

## Simulating Webhook Delivery

From the repository root:

```bash
cd backend
uv sync --locked
source ../.env
export WEBHOOK_SECRET
```

| Scenario | Command |
|---|---|
| Payment capture | `uv run python scripts/gateway_simulator.py payment` |
| Refund | `uv run python scripts/gateway_simulator.py refund` |
| Duplicate delivery | `uv run python scripts/gateway_simulator.py duplicate --count 10` |
| Invalid signature | `uv run python scripts/gateway_simulator.py invalid-signature` |
| Invalid amount | `uv run python scripts/gateway_simulator.py invalid-amount` |
| Concurrent payments | `uv run python scripts/gateway_simulator.py concurrent --count 100` |

No real money is transferred. Monetary amounts use integer paise rather than floating-point arithmetic.

## Performance Benchmarks

Five consecutive runs of 5,000 simulated payment captures were executed with ledger verification after every run. The workload consisted of unpaced `payment.captured` events with unique event IDs and a fixed amount of 50,000 paise. Duplicate deliveries, refunds, invalid payloads and injected failures were excluded from these benchmarks and evaluated separately through tests or manual experiments.

### Test environment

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
| HTTP connections | Shared connection pool |
| Events per run | 5,000 |
| Number of runs | 5 |
| Cooldown | 5 seconds |

### Results

| Run | Ingestion (events/s) | End-to-end (events/s) | P95 latency (ms) | Duration (s) |
|---|---:|---:|---:|---:|
| 1 | 688.20 | 614.13 | 963.06 | 8.142 |
| 2 | 700.79 | 633.71 | 1044.38 | 7.890 |
| 3 | 662.15 | 573.31 | 1409.91 | 8.721 |
| 4 | 674.04 | 491.57 | 2774.47 | 10.172 |
| 5 | 693.65 | 537.46 | 3762.60 | 9.303 |

| Aggregate metric | Result |
|---|---:|
| Events submitted / accepted / processed | 25,000 / 25,000 / 25,000 |
| Median ingestion throughput | 688.20 events/s |
| Median end-to-end throughput | 573.31 events/s |
| End-to-end throughput range | 491.57–633.71 events/s |
| Median per-run P95 latency | 1409.91 ms |
| Ledger transactions verified | 25,000 |
| Ledger entries verified | 50,000 |
| Missing events | 0 |
| Ledger violations | 0 |
| Successful runs | 5/5 |

### Correctness verification

After each run, the benchmark queries PostgreSQL using the exact submitted event IDs. For every event it verifies:

- The event exists and has status `PROCESSED`.
- Exactly one ledger transaction and exactly two ledger entries exist.
- One entry is a debit and the other is a credit.
- Both amounts equal the original payment amount.
- The debit account is `cash` and the credit account is `merchant_payable`.

All five runs passed these checks with no missing events, duplicate ledger postings or unbalanced transactions within the benchmark workload. This does not establish duplicate-delivery correctness under benchmark load, since the submitted IDs were unique.

See [`backend/scripts/benchmark.py`](backend/scripts/benchmark.py) for the verification query and implementation.

### Measurement methodology

- **Ingestion throughput:** accepted events divided by the time taken to submit requests and receive their responses.
- **End-to-end throughput:** processed events divided by elapsed time from the beginning of request submission until all events are observed in `PROCESSED` state.
- **Receipt-to-processed latency:** difference between the stored `processed_at` and `received_at` timestamps, in milliseconds:

```sql
EXTRACT(EPOCH FROM (processed_at - received_at)) * 1000
```

The latency includes queue waiting, polling delays and processing, but excludes the exact final commit duration. Because the workload is unpaced, P95 is sensitive to backlog accumulation and is not an isolated measure of worker execution time. Queue waiting and execution time were not measured separately. The median per-run P95 is not a pooled percentile across all 25,000 events.

Ledger verification runs outside the timed benchmark.

### Reproduce the benchmark

From the repository root:

```bash
docker compose up -d --scale worker=3
cd backend
uv sync --locked
source ../.env
export WEBHOOK_SECRET
export DATABASE_URL="postgresql+psycopg://hookwell:${POSTGRES_PASSWORD}@127.0.0.1:5432/hookwell"
```

Run a small verification benchmark:

```bash
uv run python scripts/benchmark.py --count 100 --concurrency 20
```

Run the complete benchmark:

```bash
uv run python scripts/benchmark.py \
    --count 5000 \
    --concurrency 20 \
    --runs 5 \
    --cooldown 5
```

Each run generates fresh event IDs, reports performance metrics and verifies ledger correctness. The benchmark writes simulated events and ledger records to the local application database.

### Performance observations

Ingestion throughput remained relatively stable, while end-to-end throughput varied and P95 latency increased from approximately 963 ms to 3,763 ms between the first and fifth runs. The database was not reset between runs. The root cause of the increasing latency has not been isolated.

These are short-duration local measurements, not sustained production capacity or service-level guarantees.

## Failure Handling and Recovery

| Scenario | Observed behaviour |
|---|---|
| Concurrent duplicate deliveries | One event accepted, nine duplicates acknowledged |
| Invalid signature | HTTP 401 |
| Invalid payment amount | Event marked `DEAD` without ledger posting |
| Worker downtime | 100 incoming events persisted and processed after workers restarted |
| PostgreSQL outage | HTTP 503 when event storage failed |
| PostgreSQL recovery | API and workers resumed operation after database restart |
| Worker-process crash before commit | Uncommitted ledger writes rolled back; the event was subsequently processed |

The crash experiment interrupted a worker process after ledger writes were flushed but before commit. It did not terminate a Docker worker during a sustained benchmark. These experiments validate specific failure scenarios rather than general high availability.

### Transaction boundaries and savepoints

A worker opens an outer transaction and claims an eligible event using `FOR UPDATE SKIP LOCKED`. It then opens a nested transaction (savepoint) covering ledger transaction creation, debit and credit insertion, and updates to the event's completion status and processing timestamp.

On success, the outer transaction commits the ledger and event completion together. On a recognized processing failure, rollback to the savepoint discards partial ledger writes and completion changes while retaining the event lock acquired before the savepoint. The worker can then persist retry metadata or mark the event `DEAD` within the same outer transaction.

```mermaid
flowchart TD
    A[Begin outer transaction] --> B[Claim event and lock row]
    B --> C[Create savepoint]
    C --> D[Post ledger and update completion status]
    D -->|Success| E[Release savepoint]
    D -->|Recognized failure| F[Rollback to savepoint]
    F --> G[Record retry metadata or DEAD status]
    E --> H[Commit outer transaction]
    G --> H
    D -->|Unexpected exception or crash before commit| I[Rollback outer transaction]
```

A savepoint is not an independent commit. If the outer transaction fails before commit, its uncommitted changes roll back. Rolling back the entire transaction for a recognized processing failure and recording retry metadata in a separate transaction would introduce a gap in which another worker could claim the event.

## Testing

The test suite covers signature and timestamp verification, request validation, duplicate delivery, database constraints, concurrent event claiming, retry scheduling, terminal failures, payment and refund ledger posting, savepoint rollback, worker shutdown and database error handling.

Create a dedicated test database once, if it does not already exist:

```bash
docker compose exec postgres createdb -U hookwell hookwell_test
```

From `backend`:

```bash
uv sync --locked
source ../.env
export DATABASE_URL="postgresql+psycopg://hookwell:${POSTGRES_PASSWORD}@127.0.0.1:5432/hookwell_test"
uv run alembic upgrade head
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

**Warning:** Integration test fixtures truncate database tables. Never point the test suite at a database containing important data.

## Continuous Integration

GitHub Actions automates dependency installation, Ruff linting and formatting checks, PostgreSQL setup, Alembic migrations, automated tests and Docker image build verification.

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
│   ├── ARCHITECTURE.md
│   └── screenshots/
│       └── overview.png
├── .env.example
├── compose.yaml
└── README.md
```

## Scope and Limitations

Hookwell is a backend engineering project, not a production payment gateway.

- Uses a simulated gateway, INR only and two fixed ledger accounts.
- Deduplication is event-level, not payment-level across distinct event IDs. Conflicting payloads sharing an event ID are not compared.
- Out-of-order delivery is not explicitly handled or tested. Workers claim eligible events without enforcing payment lifecycle ordering.
- Refunds are independent of their original captures; capture-before-refund ordering, cumulative refund limits and reconciliation are not enforced.
- Polling introduces queue waiting latency, and database contention can affect throughput.
- Uses a single PostgreSQL instance without high-availability replication.
- Dashboard and simulator lack production authentication and authorization.
- No sustained-load, distributed deployment or production performance guarantees.

## Future Improvements

- Investigate increasing tail latency and compare different worker counts.
- Test worker-container termination during active benchmark workloads.
- Add payment lifecycle ordering and refund reconciliation.
- Introduce operational metrics, authenticated dashboard access and controlled dead-event replay.

## Stopping the Application

```bash
docker compose down
```

The PostgreSQL volume persists when containers are stopped or removed using this command. Avoid `docker compose down -v` unless you intentionally want to delete the stored events and ledger data.
