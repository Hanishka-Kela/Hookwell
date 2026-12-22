# Hookwell architecture

## 1. Design goals

Persist valid signed events before acknowledging them, tolerate duplicate deliveries, process independent events concurrently, and keep financial postings consistent with event completion. This is a local payment-processing simulation, not a production payment gateway.

## 2. Components

```mermaid
flowchart LR
    G[Gateway simulator] --> A[FastAPI receiver]
    D[Browser dashboard] <--> A
    A --> P[(PostgreSQL)]
    W1[Worker 1] <--> P
    W2[Worker 2] <--> P
    W3[Worker 3] <--> P
    M[Alembic migration job] --> P
```

FastAPI handles ingestion, health checks and dashboard requests. PostgreSQL stores events and ledger records. Workers poll the database independently. Alembic initializes and upgrades the schema before the API and workers start. Docker Compose coordinates the local services and persists database data in a named volume.

## 3. Webhook ingestion

```mermaid
sequenceDiagram
    participant G as Gateway
    participant A as FastAPI
    participant P as PostgreSQL
    G->>A: POST /webhooks with signed raw body
    A->>A: Verify signature, timestamp and payload structure
    A->>P: Insert pending event
    alt New event committed
        P-->>A: Commit succeeds
        A-->>G: HTTP 200 accepted
    else Duplicate provider and event ID
        P-->>A: Unique constraint violation
        A->>P: Rollback
        A-->>G: HTTP 200 duplicate
    else Database failure
        A-->>G: HTTP 503
    end
```

The signature is HMAC-SHA256 over the timestamp, a literal period and the original request bytes. The receiver compares signatures securely and checks a five-minute timestamp tolerance. Structural validation occurs before storage; financial validation occurs in the worker.

The database uniqueness constraint, rather than a preliminary existence check, arbitrates concurrent duplicate inserts. Only the expected uniqueness violation is treated as a duplicate. A lost HTTP response does not imply a lost event: a sender can retry with the same event ID and a fresh timestamp and signature.

## 4. Database model

```mermaid
erDiagram
    EVENTS ||--o| LEDGER_TRANSACTIONS : produces
    LEDGER_TRANSACTIONS ||--o{ LEDGER_ENTRIES : contains
    EVENTS {
        uuid id PK
        string provider
        string event_id
        string provider_payment_id
        string event_type
        bytes raw_payload
        enum status
        int attempt_count
        datetime next_attempt_at
        string last_error
        datetime received_at
        datetime processed_at
    }
    LEDGER_TRANSACTIONS {
        uuid id PK
        uuid event_id FK
        datetime created_at
    }
    LEDGER_ENTRIES {
        uuid id PK
        uuid transaction_id FK
        string account
        enum direction
        bigint amount
    }
```

Important constraints: unique `(provider, event_id)`; nonnegative attempt count; processed status consistent with processed timestamp; unique ledger transaction per event; positive ledger amount; permitted account names; unique direction per ledger transaction. A partial index supports pending-event scheduling. The service creates exactly two equal-value entries; the database constraints alone do not enforce complete balanced postings.

## 5. Worker transaction boundary

```mermaid
flowchart TD
    A[Begin database transaction] --> B[Claim eligible pending row with SKIP LOCKED]
    B --> C{Event found?}
    C -->|No| D[End transaction and wait]
    C -->|Yes| E[Create savepoint]
    E --> F[Validate and post ledger entries]
    F -->|Success| G[Mark event PROCESSED]
    G --> H[Commit outer transaction]
    F -->|Known processing failure| I[Rollback savepoint]
    I --> J[Record retry or DEAD status]
    J --> H
    F -->|Unexpected error or crash| K[Rollback outer transaction]
```

Each worker selects one eligible pending event ordered by scheduled attempt time and ID. `FOR UPDATE SKIP LOCKED` allows other workers to claim different rows rather than waiting for the locked event. The outer transaction holds the row lock through processing. A nested savepoint allows known processing failures to discard partial ledger changes while preserving the outer transaction for failure metadata. Successful ledger posting and event completion commit together.

A crash before commit releases the row lock when the connection is closed and rolls back uncommitted changes. Another worker can claim the still-pending event. A unique ledger transaction per event provides a further database-level safeguard. These guarantees apply to database effects for a single event, not arbitrary external side effects or distinct events representing the same payment.

## 6. Event states and retries

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PROCESSED: Successful atomic posting
    PENDING --> PENDING: Retryable failure or transaction rollback
    PENDING --> DEAD: Permanent failure or retry limit
```

The worker polls at approximately one-second intervals when idle. Explicit retryable processing failures increment the failure count and schedule exponential backoff. With five maximum failed attempts, the delays before subsequent attempts are 5, 10, 20 and 40 seconds. Permanent validation failures become DEAD immediately. Database operational failures are handled separately with a five-second retry wait; they do not necessarily consume event retry attempts. Unexpected programming errors propagate rather than being silently classified as retryable. The retry infrastructure is tested with injected failures; the simple ledger service primarily produces permanent validation failures.

## 7. Ledger posting

| Event | Debit | Credit |
|---|---|---|
| payment.captured | cash | merchant_payable |
| refund.processed | merchant_payable | cash |

Amounts are positive integer paise, with INR as the supported currency. Each processed event produces one transaction and two equal-value entries. The refund model reverses the accounting direction but does not validate a corresponding capture or enforce refund limits.

## 8. Why PostgreSQL instead of a separate broker?

Writing an event to PostgreSQL and independently publishing it to Redis creates a dual-write problem: a crash between operations can leave a stored event without a queued job. Keeping the queue in PostgreSQL makes the initial durable insert sufficient to schedule work. The same database transaction can also update event status and ledger records atomically.

This reduces infrastructure complexity for the project's scope. Trade-offs include polling latency, database contention, queue-table growth and limited independent scaling. A transactional outbox with a separate broker could be considered for workloads requiring different delivery or scaling characteristics. Redis is not required by the processing design.

## 9. Failure verification

| Scenario | Observed behaviour |
|---|---|
| Concurrent duplicate delivery | One accepted event; remaining deliveries acknowledged as duplicates |
| Invalid signature | Rejected with HTTP 401 |
| Invalid amount | Stored event becomes DEAD without ledger posting |
| Workers stopped | Events remain pending; backlog processed after restart |
| Database stopped | Health and webhook storage return HTTP 503; processing resumes after recovery |
| Crash after ledger flush, before commit | Pending event recovered with one ledger transaction and two entries |

The crash experiment used a deliberately terminated local worker process, not every possible crash timing or infrastructure failure. No claim is made about disaster recovery, replication failover or exactly-once external delivery.

## 10. Operational and security boundaries

The API and PostgreSQL ports are bound to localhost in Compose. The dashboard and simulator are development interfaces, not production-authorized endpoints. Webhook secrets must remain server-side. Production deployment would require authentication and authorization for dashboard data, payload redaction, request-size limits, rate limiting, TLS, monitoring, backup and retention policies, and more extensive load and failure testing.

The health endpoint checks database connectivity; it does not prove that workers are making progress. Pending-event age, dead-event counts and processing throughput would be useful operational metrics. A controlled one-versus-three-worker benchmark remains to be documented.
