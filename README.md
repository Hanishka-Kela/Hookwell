# Hookwell

A payment webhook processing service built with FastAPI and PostgreSQL. Hookwell accepts signed payment events, stores them durably before acknowledging delivery, and processes them asynchronously into a double-entry ledger.

## Why Hookwell?

Payment providers may deliver the same webhook more than once. Workers may crash, databases may become unavailable, and an HTTP response may be lost after a successful database commit. Hookwell explores how to handle these failures without duplicating ledger postings for the same event or losing acknowledged events under normal database durability assumptions.

## Features

- HMAC-SHA256 signature verification and a five-minute timestamp tolerance.
- Event-level idempotency enforced by a database uniqueness constraint.
- PostgreSQL-backed durable queue with three independent workers.
- Concurrent event claiming using `FOR UPDATE SKIP LOCKED`.
- Atomic ledger posting and event completion, with savepoints for processing failures.
- Exponential retry backoff and terminal dead-event status.
- Health endpoint, payment gateway simulator and browser dashboard.
- Docker Compose infrastructure, Alembic migrations, pytest and GitHub Actions CI.

## Architecture

```mermaid
flowchart TD
    G[Payment gateway simulator] -->|Signed webhook| A[FastAPI]
    UI[HTML CSS JS dashboard] <-->|HTTP| A
    A -->|Commit event before HTTP 200| E[(PostgreSQL events)]
    E -->|Claim eligible event| W[Three worker processes]
    W -->|Atomic transaction| L[(Ledger transactions and entries)]
    W -->|Update event status in same transaction| E
```

The events and ledger tables reside in the same PostgreSQL database. See [Architecture](docs/ARCHITECTURE.md) for the transaction boundaries, failure scenarios and design trade-offs.

## Tech stack

Python 3.12, FastAPI, SQLAlchemy, psycopg, PostgreSQL 17, Alembic, uv, Docker Compose, pytest, Ruff, GitHub Actions, HTML, CSS and vanilla JavaScript.

## Getting started

Prerequisites: Git, Docker with Compose, and uv for local scripts and tests.

```bash
git clone https://github.com/Hanishka-Kela/Hookwell.git
cd Hookwell
cp .env.example .env
```

Edit `.env` and set `POSTGRES_PASSWORD` and `WEBHOOK_SECRET` to strong, shell-safe values. A random hexadecimal secret can be generated with `openssl rand -hex 32`. Do not commit `.env`.

```bash
docker compose config --quiet
docker compose build migrate
docker compose up -d
docker compose ps -a
curl http://127.0.0.1:8000/health
```

Open the dashboard at <http://127.0.0.1:8000/> and interactive API documentation at <http://127.0.0.1:8000/docs>. This is a local development deployment, not an authenticated production dashboard.

## Simulate webhook delivery

From the repository root:

```bash
cd backend
uv sync --locked
source ../.env
export WEBHOOK_SECRET
uv run python scripts/gateway_simulator.py payment
uv run python scripts/gateway_simulator.py refund
uv run python scripts/gateway_simulator.py duplicate --count 10
uv run python scripts/gateway_simulator.py invalid-signature
uv run python scripts/gateway_simulator.py invalid-amount
```

The simulator uses a custom test gateway protocol. Amounts in webhook payloads are integer paise. No real money is moved.

## Benchmarks

Local measurements on a MacBook Air using Docker Compose, three workers and 20 concurrent request threads with a shared HTTP connection pool:

| Events | Accepted | Processed | Ingestion (events/s) | End-to-end (events/s) | P95 processing latency |
|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 100 | 585.67 | 195.38 | 340.08 ms |
| 1,000 | 1,000 | 1,000 | 756.60 | 495.81 | 992.75 ms |
| 5,000 | 5,000 | 5,000 | 766.93 | 749.28 | 962.90 ms |

All 6,100 events in these successful runs were accepted and processed. The 5,000-event run completed in 6.673 seconds. These are single-run development measurements from before the dashboard was added, not sustained production capacity. Processing latency uses stored timestamps rather than exact commit completion. An earlier 5,000-request run experienced transport failures; subsequent runs using connection pooling succeeded. The root cause was not isolated conclusively.

To reproduce from `backend` with the local stack running:

```bash
source ../.env
export WEBHOOK_SECRET
export DATABASE_URL="postgresql+psycopg://hookwell:${POSTGRES_PASSWORD}@127.0.0.1:5432/hookwell"
uv run python scripts/benchmark.py --count 5000 --concurrency 20
```

## Testing

Create a dedicated local test database once, if it does not already exist:

```bash
docker compose exec postgres createdb -U hookwell hookwell_test
```

From `backend`:

```bash
source ../.env
export DATABASE_URL="postgresql+psycopg://hookwell:${POSTGRES_PASSWORD}@127.0.0.1:5432/hookwell_test"
uv run ruff check .
uv run ruff format --check .
uv run alembic upgrade head
uv run pytest
```

Never point integration tests at a database containing important data: test fixtures truncate tables.

Manually exercised scenarios include duplicate delivery, invalid signatures, invalid amounts, concurrent ingestion, worker downtime, database outage and recovery, and a worker-process crash after ledger writes but before commit.

## Scope and limitations

- Simulated gateway, INR only, two fixed ledger accounts.
- Deduplication is by provider and event ID, not by payment ID across distinct events.
- Refunds are not reconciled against original captures or cumulative refund limits.
- No production authentication, real payment provider integration, or high-availability database deployment.
- The database is the queue; no Redis broker is needed. Remove any leftover unused Redis environment variables from Compose.
- Dashboard and simulator are intended for local development only.

Stop the stack with `docker compose down`. Avoid `docker compose down -v` unless you intentionally want to erase the database volume.
