# Engineering Challenge — Atomic CSV order import

## 1. Selected Business Functionality

Import a batch of production orders into the factory dataset through `POST /api/orders/import`. The caller supplies one CSV file. A successful import appends one production operation per order, advances the factory revision once, and returns the total order count and new revision. The scope starts at upload and ends at the import response. Schedule generation, telemetry, and human approval are outside that boundary. The currently applied schedule matters only as an import precondition.

## 2. Business Value and Execution Overview

Production planners can bring orders into the planning dataset in one batch. A rejected row must never leave some orders available to a future solver run while others are missing. The revision identifies the dataset on which future planning is based and prevents a succession of changes from building on an outdated applied schedule.

The project uses Streamlit for the operator interface, FastAPI for HTTP, Python services and Pydantic for domain logic, and SQLAlchemy with psycopg and PostgreSQL for persistence. Alembic manages the schema. The dashboard submits multipart data using its shared HTTPX client. The route reads and decodes the upload, then calls `Workflow.import_csv`. The workflow acquires the factory advisory lock, reloads the persisted factory and applied version, checks revision compatibility, calls the CSV domain service, and saves the validated factory. The request dependency manages the existing transaction.

The diagram follows that execution path. **Proposed** labels identify changes to its reliability behavior. The current implementation already serializes factory writes, validates the batch before saving, and rolls back transaction failures. It has a 5-second driver connect timeout and no import-specific deadline, automatic retry, request receipt, or structured phase logging. The route currently returns its response payload before the transaction dependency exits. With request-scoped dependency teardown in the pinned FastAPI runtime, the response can be sent before commit completes. The proposed import-specific transaction runner places commit inside the handler's success boundary.

Source entry points are [dashboard upload](../dashboard/pages/resources.py), [HTTP client](../dashboard/components/client.py), [production routes](../app/api/routes/production.py), [workflow service](../app/services/workflow.py), [CSV service](../app/services/data_service.py), [factory repository](../app/repositories/factory_repository.py), [transaction dependency](../app/database/database.py), and [error handlers](../app/main.py).

## 3. Workflow Diagram

```mermaid
flowchart TD
    N01["N01 Receive and decode upload"]
    N02["N02 Open transaction and lock factory"]
    N03{"N03 Resolve request receipt<br/>Proposed"}
    N04{"N04 Load factory and check revision"}
    N05["N05 Parse CSV and validate candidate factory"]
    N06["N06 Flush factory changes and proposed receipt"]
    N07["N07 Close transaction successfully"]
    N08["N08 Return import result"]
    N09{"N09 Close failed attempt and decide recovery"}
    N10["N10 Return final error"]

    N01 -->|Decoded CSV and request context| N02
    N01 -->|Invalid upload or intake timeout| N09
    N02 -->|Locked transaction| N03
    N02 -->|Open or lock failure| N09
    N03 -->|No matching receipt or no key| N04
    N03 -->|Same key and content, stored result| N07
    N03 -->|Key mismatch or lookup failure| N09
    N04 -->|Initialized and revision compatible| N05
    N04 -->|Missing factory, stale reference, or load failure| N09
    N05 -->|Fully validated candidate| N06
    N05 -->|Invalid batch or deadline exceeded| N09
    N06 -->|Flushed writes and pending result| N07
    N06 -->|Write failure| N09
    N07 -->|Transaction closed and result confirmed| N08
    N07 -->|Commit rejected or outcome uncertain| N09
    N09 -->|Proposed single eligible retry| N02
    N09 -->|Terminal failure or retry exhausted| N10
```

N07 joins a fresh import and a replay. N09 joins failure paths and owns the retry decision. The database-dependent work runs sequentially under one lock and one transaction. Independent requests may decode uploads concurrently, then serialize at N02. Parallel writes within an import would compromise the single revision and atomicity guarantees. In today's code, execution goes from N02 directly to N04, and the request dependency performs N07 during teardown. The diagram shows the proposed ordering of durable confirmation and HTTP delivery.

## 4. Node Contracts

| ID and name | Objective and technology | Input | Output and validation |
| --- | --- | --- | --- |
| N01 Receive and decode upload | FastAPI, multipart parser, and Python decode the upload. Proposed middleware supplies a request ID and intake controls. | Multipart POST containing `file`, optionally an `Idempotency-Key` after hardening. | UTF-8 text and request context, or intake failure. Existing route reads at most 2,000,001 file bytes, rejects more than 2,000,000, and accepts a UTF-8 BOM. Proposed controls validate the optional key as 1–128 ASCII letters, digits, dots, underscores, or hyphens and hash the original file bytes with SHA-256. |
| N02 Open transaction and lock factory | SQLAlchemy, psycopg, and PostgreSQL acquire the transaction-level advisory lock `72419001`. | Decoded upload context and attempt number. | Open session and transaction owning the lock, plus the original context. Proceed only after the lock statement succeeds. Use a new session for any retry. |
| N03 Resolve request receipt | Proposed SQLAlchemy lookup in a PostgreSQL receipt table under the same lock. | Locked context, optional key, and original byte hash. | Pass a missing receipt or omitted key to N04. Return the stored `{orders, revision}` to N07 if hashes match. A different hash for the same key yields 409. Validate the stored result shape and treat an unreadable receipt as a server failure. |
| N04 Load factory and check revision | The repository reconstructs the factory with Pydantic and reads the currently applied version, if any. | Locked transaction and fresh-import context. | Validated `Factory` with base revision `r`. Require an initialized factory and either no applied version or an applied version whose `basis_revision` equals `r`. |
| N05 Parse CSV and validate candidate factory | Python `csv.DictReader` and Pydantic validate rows, build operations, and validate the merged dataset. | Factory at `r` and decoded CSV. | Candidate factory at `r + 1` or validation error. Header names as a set must equal `id, product_id, quantity, received, deadline, priority`. Require at least one order, positive quantity and deadline, nonnegative receipt time, and priority 1–10. Factory validation checks unique IDs, known products, deadline at or after receipt, receipt within the horizon, compatible capacity, and exactly one operation per order. Each new operation is `OP-<order id>`. The current header check is set-based. Explicit duplicate-header rejection is proposed. |
| N06 Flush factory changes and proposed receipt | SQLAlchemy merges the factory records and flushes dependency layers. The proposed runner inserts the receipt in the same transaction when a key is present. | Validated candidate, locked transaction, request key and hash if present. | Pending result with total candidate order count and candidate revision. Enforce database keys and foreign keys through flush. The proposed receipt has a unique key within the CSV-import operation and stores the original hash and pending result. |
| N07 Close transaction successfully | SQLAlchemy closes the successful transaction. The proposed runner waits for that close before returning the result. | Open transaction with either flushed writes or a verified receipt result. | Confirmed result and released lock after successful transaction exit. Commit errors go to N09. Track whether commit had started to classify ambiguous outcomes. |
| N08 Return import result | FastAPI serializes the confirmed result. | Confirmed result and request context. | HTTP 201 with `orders` as the total count and `revision` as the import revision. On a replay these values come from the original receipt, even if the factory has advanced. |
| N09 Close failed attempt and decide recovery | SQLAlchemy rolls back an open failed transaction and closes its session. Proposed runner classifies the outcome and applies one bounded retry where safe. | Failure, request context, phase, and optional transaction or session. | Either original upload context with an incremented attempt number or a terminal error descriptor. Retry requires confirmed pre-commit failure, completed cleanup, an eligible SQLSTATE, and sufficient remaining budget. |
| N10 Return final error | FastAPI maps the classified terminal outcome to an HTTP response. | Terminal error descriptor and request context. | Error response with no success result. Existing mappings include 422 for invalid input, 404 for missing factory, 409 for stale applied revision, and 503 for SQLAlchemy or configuration errors. Proposed mappings add 413 for intake size, 408 for intake timeout, 409 for key mismatch, and a distinct 503 error code for unknown commit outcome. Unexpected failures use 500. |

Domain rules and available test cases are in [domain schemas](../app/schemas/domain.py) and [domain tests](../tests/test_domain.py).

## 5. Reliability Plan

The limits below are **proposed initial targets** for the local PostgreSQL deployment. The transaction runner uses a monotonic 30-second request budget from intake, a 15-second cap per transaction attempt, and a 3-second reserve for cleanup and response. Each phase cap is further reduced by the remaining budget. Start another attempt only with room for backoff, a full attempt, and cleanup. Intake has an independent 5-second cap within the request budget. The existing dashboard client sets a shared 330-second HTTPX timeout and performs no application-level retry.

Enforce intake limits at the ASGI receive boundary before multipart parsing completes. Count bytes regardless of whether `Content-Length` is supplied, allow up to 2,100,000 bytes for the multipart envelope, and preserve the existing 2,000,000-byte file cap. Bound pool checkout and use PostgreSQL transaction-local `lock_timeout` and per-statement `statement_timeout` set against the remaining budget. Check the deadline between CSV rows and around whole-model validation. Python validation and in-flight database or network operations can overrun a cooperative deadline. In that case, discard the session when control returns, classify any in-flight commit as uncertain unless proven rejected, and suppress a success response without confirmation. Measure phase durations before tuning these targets.

All proposed phase logs share `request_id`, node ID, attempt number, duration, and outcome. Return the request ID as a response header. Exclude uploaded rows, raw idempotency keys, and database credentials from logs.

| Node | Proposed timeout and retry | Fallback and idempotency | Additional log fields |
| --- | --- | --- | --- |
| N01 | 5 s. Zero retries. | Reject invalid, oversized, or incomplete uploads before acquiring the factory lock. A repeated upload has no write effect at this node. | File byte count and rejection category. |
| N02 | Pool checkout up to 1 s, driver connection up to the existing 5 s, lock wait up to 2 s, all within the attempt budget. No local retry. | N09 can restart from this node. The transaction-level lock serializes compliant writers and releases on transaction end. | Lock wait, connection phase, and SQLSTATE when available. |
| N03 | 1 s lookup. No local retry. | No key or no receipt continues to N04. Matching receipt returns its recorded result. Different content is rejected. Receipt protection lasts while the database retains the receipt. The initial proposal has no automatic expiry. | Receipt hit, miss, omitted, or mismatch. |
| N04 | 3 s phase budget with remaining time applied to each query. No local retry. | Missing factory requires initialization. Stale applied revision requires an up-to-date applied schedule before a fresh import. The check runs again on retry under the new lock. | Factory revision, applied version ID and basis revision when present. |
| N05 | 3 s cooperative budget. Zero retries for validation or CPU deadline failures. | Reject the complete batch. The function builds a candidate from a copy and duplicate order IDs prevent a second insert even without a key. | Row count, line number if available, and validation category. |
| N06 | 5 s phase budget with remaining time applied to each statement. No local retry. | Roll back all staged records and the receipt on failure. The receipt uniqueness constraint is a database backstop to the lock-protected lookup. | Rows staged, target revision, and SQLSTATE when available. |
| N07 | 2 s target within the remaining budget. Never auto-retry a failed or interrupted commit. | A known rejection returns an error. If acknowledgement was lost, a caller with a key can resubmit the same bytes and key. N03 resolves the outcome after N02 obtains the lock. One transaction contains both the factory revision and receipt. | Commit started, confirmed, rejected, or uncertain, plus revision. |
| N08 | 1 s application response target. Zero server retries. | A lost HTTP response can be recovered by resubmitting with the same key. Replaying the stored response has no second write effect. | HTTP status, revision, count, and replay flag. |
| N09 | Within the 3 s reserved tail for cleanup and response. At most one retry after 200 ms backoff for pre-commit lock timeout `55P03`, deadlock `40P01`, or serialization failure `40001`. | Roll back and close the failed session before backoff. If cleanup fails or the budget is insufficient, return the terminal error. Restart under the lock and re-read database state. Never rerun merely because HTTP delivery failed. | Failing node, SQLSTATE, cleanup outcome, and retry decision. |
| N10 | 1 s application response target within the reserve. Zero retries. | Respond with a safe error. On an ambiguous outcome without a key, reconcile using the existing order data and factory revision before attempting a new upload. Duplicate IDs prevent blindly inserting the same orders twice but do not recover the original response. | HTTP status, stable error code, and outcome certainty. |

The proposed receipt can be a small Alembic-managed table with a primary key on the import key, a 32-byte digest, an order count, and a revision. This factory is local and single-tenant. A keyed client must reuse its original key and file bytes after an uncertain outcome. Under concurrent identical submissions, the second transaction waits at N02 and observes either the committed receipt or no receipt following rollback. A different keyed batch reusing the same key gets 409 before factory validation. With no key, the existing duplicate-ID and revision checks remain the protection.

Verify hardening with concurrent identical requests, mixed valid and invalid rows, a held advisory lock, and a forced failure during flush. Check both table contents and the factory revision after every outcome. Separately inject a known commit rejection, a lost commit acknowledgement, and an HTTP disconnect after commit. The last two cases should recover the original result with the same key and show only one committed revision advance.

## 6. Technology Rationale

| Technology | Role and problem solved | Alternative and trade-off |
| --- | --- | --- |
| Streamlit and HTTPX | Existing planner upload screen and shared HTTP client provide a direct multipart submission through the same API used by other clients. | A dedicated frontend would require a separate UI build and deployment for a single form. A command-line HTTP client remains useful for integration checks. |
| FastAPI and multipart parsing | Reuse the existing upload contract, typed dependency wiring, and error handling. An import-specific handler boundary makes commit confirmation explicit. | A background queue would require job tracking and polling. The capped synchronous request already returns the batch's final result. |
| Python standard library | `csv` handles delimiter and quoting rules. Proposed `hashlib`, monotonic timing, and standard logging cover receipt matching, budgeting, and trace records. | Pandas adds a dependency and type inference where explicit row validation is needed. An external tracing platform is optional once structured records exist. |
| Pydantic | `Order` validates fields and `Factory` checks cross-entity rules on the same types reused throughout planning. | Database constraints help enforce relational integrity but would duplicate compatibility and capacity logic if used as the sole validator. |
| SQLAlchemy and psycopg | Reuse the repository, scoped sessions, dependency-ordered flushes, and transaction control. The driver exposes PostgreSQL SQLSTATE for the proposed classifier. | Direct driver SQL would duplicate mappings and session behavior. Bulk loading would require staging and equivalent validation for a capped input. |
| PostgreSQL and Alembic | PostgreSQL provides atomic revision, order, operation, and receipt writes and a transaction lock shared across app processes. Alembic versions the proposed receipt schema with the project migrations. | An in-process mutex only coordinates one process. Redis adds a separate failure domain and cannot atomically commit its receipt alongside these PostgreSQL writes. |

The existing dependency set is recorded in [requirements.txt](../requirements.txt) and the [Windows lockfile](../requirements-lock-windows-py312.txt).

## 7. Complete Execution Example

Start from a freshly seeded synthetic factory with 12 orders, no applied version, and base revision `r`. Use the repository's [example CSV](../data/imports/orders_example.csv).

```csv
id,product_id,quantity,received,deadline,priority
CSV-01,P1,40,120,450,5
CSV-02,P4,60,120,520,3
```

1. **N01** receives the file in multipart field `file` and decodes it. With the proposal enabled, the client sends key `seed-import-001` and the server hashes the original bytes.
2. **N02 → N03 → N04** acquires the lock, finds no receipt for the new key, and loads the seeded factory. The missing applied version allows the import.
3. **N05** validates both orders and the merged factory, creates `OP-CSV-01` and `OP-CSV-02`, and sets revision to `r + 1`.
4. **N06 → N07 → N08** flushes the factory and any receipt, confirms transaction success, then returns HTTP 201 with 14 total orders and revision `r + 1`.
5. If the original response was lost, the proposed recovery follows **N01 → N02 → N03 → N07 → N08**. The call with the same bytes and key again returns 14 and `r + 1`, with no additional revision change.
6. In a separate run from the seeded state, change the second row's product to `UNKNOWN` and submit it as a new request. **N05 → N09 → N10** yields HTTP 422. The factory still has 12 orders and revision `r`. If the first lock attempt instead reaches its proposed wait cap, **N02 → N09 → N02** retries once when the request budget allows. A second lock failure ends at **N10** with HTTP 503 and no changes.
