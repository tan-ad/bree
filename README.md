# Design Document: AI-Powered Loan Application Processor

## 1. Overview & Architecture
This project is a lightweight, strictly-typed backend service for processing loan applications. It implements a scoring engine, an enforced state machine, and a robust webhook layer. 

**Tech Stack:**
*   **Language:** Python 3.10+
*   **Web Framework:** FastAPI (Provides automatic OpenAPI docs, Pydantic validation for structured data, and fast routing)
*   **Database:** SQLite (`sqlite3` standard library) - No heavy ORMs to keep the footprint minimal.
*   **Configuration:** `config.json` for scoring weights and thresholds.

---

## 2. Resolving Deliberate Ambiguities

### A. The Income Tolerance Ambiguity (10%)
**Interpretation:** A **±10% mathematical window** in either direction. 
**Formula:** `abs(stated_income - documented_income) / stated_income <= 0.10`
**Defense (for Loom):** Applicants frequently estimate their income slightly wrong in both directions. Sometimes they report net instead of gross (resulting in documented being *higher* than stated), and sometimes they round up generously (resulting in documented being *lower*). A bidirectional 10% tolerance handles natural human error fairly while preventing egregious fraud.

### B. The Retry vs. Audit Trail Conflict
**The Conflict:** Product wants auto-retries on failure. Finance wants a unique audit record per retry. Engineering requires idempotency (same `transaction_id` = no-op).
**The Resolution:** 
1. The `audit_logs` database table uses a freshly generated `UUID` as its primary key (satisfying Finance's need for a unique ID per log).
2. The table also stores the `transaction_id` from the webhook payload.
3. **Idempotency check:** When a webhook arrives, we query `audit_logs` for the `transaction_id`. If it exists, we raise a `WebhookReplayError`, catch it, and return a `200 OK` without changing state. 
4. **Retry handling:** For an actual *retry* to be valid, the external disbursement system must send a *new* `transaction_id` for the subsequent attempt. This allows us to log a new row in `audit_logs`, map it to the application, and transition the state machine again.

---

## 3. Data Models (SQLite)

### Table: `applications`
| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | TEXT (UUID) | Primary Key |
| `email` | TEXT | Applicant email |
| `loan_amount` | INTEGER | Requested amount |
| `status` | TEXT | Current state machine status |
| `score` | INTEGER | Calculated rubric score |
| `created_at` | DATETIME | Timestamp for 5-minute duplicate check |
*(Note: Additional fields from the payload like `stated_income`, `bank_ending_balance`, etc., are also stored here for admin review purposes).*

### Table: `audit_logs`
| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | TEXT (UUID) | Primary Key (Finance Unique Retry ID) |
| `application_id` | TEXT (UUID) | Foreign Key -> `applications.id` |
| `transaction_id` | TEXT | Provided by webhook |
| `status` | TEXT | `success` or `failed` |
| `created_at` | DATETIME | Timestamp of webhook receipt |

---

## 4. Application State Machine

The state machine is strictly enforced using a Python dictionary mapping states to allowed transitions.

```python
VALID_TRANSITIONS = {
    "submitted": ["processing"],
    "processing":["approved", "denied", "flagged_for_review"],
    "flagged_for_review":["approved", "denied", "partially_approved"],
    "approved": ["disbursement_queued"],
    "partially_approved": ["disbursement_queued"],
    "disbursement_queued":["disbursed", "disbursement_failed"],
    "disbursement_failed": ["disbursement_queued"]
}
```
**Mid-Spec Migration Handling:** The product requirement to add `partially_approved` was accommodated simply by adding it to the `flagged_for_review` allowed transitions and allowing it to proceed to `disbursement_queued`. Because the state transitions are centrally defined, existing "in-flight" applications are not broken by this addition.

---

## 5. Core Workflows

### 1. Application Submission (`POST /applications`)
1. **Duplicate Check:** Query DB for `email == payload.email` AND `loan_amount == payload.loan_amount` AND `created_at > (NOW - 5 minutes)`. Raise `DuplicateApplicationError` if found.
2. **Initialize:** Insert into DB with status `submitted`.
3. **Transition:** Update status to `processing`.
4. **Score:** Load `config.json`. Calculate rubric.
5. **Decide:** Compare score to configured thresholds. Transition to `approved`, `denied`, or `flagged_for_review`.
6. **Queue (if approved):** Transition to `disbursement_queued`.

### 2. Webhook Processing (`POST /webhook/disbursement`)
1. **Idempotency Check:** Search `audit_logs` for `transaction_id`. If found, raise `WebhookReplayError`.
2. **Log Audit:** Generate new UUID, insert record into `audit_logs`.
3. **Transition State:** Move application from `disbursement_queued` to either `disbursed` or `disbursement_failed`.

---

## 6. Error Handling

String-based exceptions are forbidden. The following custom classes inherit from Python's base `Exception` and are caught by FastAPI exception handlers to return standard HTTP responses.

```python
class InvalidStateTransitionError(Exception):
    """Raised when an illegal state change is attempted."""

class DuplicateApplicationError(Exception):
    """Raised when same email/amount is submitted within 5 mins."""

class WebhookReplayError(Exception):
    """Raised to silently handle idempotent webhook replays."""
```

---

## 7. Answers to "Open Questions" (Prep for Loom Video)

*   **What happens if a disbursement webhook never arrives? How long do you wait?**
    *   *Answer:* I would implement a CRON job or background worker that sweeps for applications stuck in `disbursement_queued` for > 24 hours. It would flag them for manual review or trigger an alert to the engineering team, as this indicates an upstream failure with the payment provider.
*   **If you changed scoring weights, would existing approved applications need re-evaluating?**
    *   *Answer:* No. State machines represent the *immutable history* of a decision at a specific point in time. Applications already in `approved` or `disbursed` states remain valid based on the policies active at their time of submission.
*   **How would you extend this to support multiple document types?**
    *   *Answer:* I would abstract the "Income Verification" module into a strategy pattern. Instead of a hardcoded JSON check, the system would look at a `document_type` field and route to a specific parser (e.g., `TaxReturnVerifier`, `OfferLetterVerifier`), returning a standardized `verified_income` integer back to the scoring engine.
*   **What would you change if this needed to handle 10,000 applications per day?**
    *   *Answer:* I would replace SQLite with PostgreSQL to handle concurrent database writes. I would also decouple the scoring engine from the HTTP request cycle using a message broker (like RabbitMQ or Redis/Celery) so the API instantly returns a `202 Accepted` and processes the scoring asynchronously.
