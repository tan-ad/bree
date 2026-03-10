# AI-Powered Loan Application Processor

Backend take-home implementation for scoring, strict state transitions, disbursement webhook orchestration, duplicate prevention, and admin review workflows.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Architecture

- FastAPI for typed request/response validation and endpoint routing.
- SQLite (`sqlite3`) for persistence.
- Config-driven scoring thresholds/weights and operational settings via `config.json`.
- Explicit state machine in `app/state_machine.py` (transitions are enforced, not inferred).

## Ambiguity Decisions

### Income verification tolerance (10%)
Interpretation is a symmetric ±10% window:

`abs(stated_monthly_income - documented_monthly_income) / stated_monthly_income <= 0.10`

This handles normal reporting variance in either direction while still rejecting major inconsistencies.

### Retry idempotency vs audit trail
- Replay protection is keyed by `transaction_id` in `audit_logs` (unique index).
- Every new retry attempt must use a new `transaction_id`, so each attempt gets a distinct audit log row (`id` is a UUID).
- Replayed `transaction_id` returns `200` and performs no state change.

## Data Model

### `applications`
- `id` (UUID text PK)
- Applicant snapshot fields:
  - `applicant_name`, `email`, `loan_amount`, `stated_monthly_income`, `employment_status`
  - `documented_monthly_income`, `bank_ending_balance`, `bank_has_overdrafts`, `bank_has_consistent_deposits`
  - `monthly_withdrawals`, `monthly_deposits`
- Workflow fields:
  - `status`, `score`, `score_breakdown_json`, `created_at`
  - `review_note`, `reviewed_by`, `reviewed_at`
  - `disbursement_queued_at`, `disbursement_attempt_count`, `last_disbursement_webhook_at`
  - `manual_review_reason`

### `audit_logs`
- `id` (UUID text PK)
- `application_id` (FK to `applications.id`)
- `transaction_id` (unique, idempotency key)
- `status` (`success` | `failed`)
- `webhook_timestamp` (provider timestamp from payload)
- `created_at` (ingestion timestamp)

## Scoring Engine

Scoring factors (weights from `config.json`):
- Income Verification: 30
- Income Level: 25
- Account Stability: 20
- Employment Status: 15
- Debt-to-Income: 10

Threshold policy:
- `score >= approval` => `approved`
- `score < review_min` => `denied`
- otherwise => `flagged_for_review`

Extra rule in config:
- If all financial document signals are missing and `require_manual_review_when_documents_missing=true`, the application is flagged for review unless it already meets auto-approval.

## State Machine

```text
submitted -> processing -> approved | denied | flagged_for_review
flagged_for_review -> approved | denied | partially_approved
approved -> disbursement_queued
partially_approved -> disbursement_queued
disbursement_queued -> disbursed | disbursement_failed | flagged_for_review
disbursement_failed -> disbursement_queued | flagged_for_review
```

Invalid transitions raise `InvalidStateTransitionError` and return a structured 409.

## Endpoints

### Application submission
- `POST /applications`
  - Rejects duplicate `email + loan_amount` within 5 minutes.
  - Duplicate response includes `original_application_id`.

### Disbursement webhook
- `POST /webhook/disbursement`
  - Payload:
    - `application_id`
    - `status`: `success | failed`
    - `transaction_id`
    - `timestamp` (ISO8601)
  - Replay of same `transaction_id` => idempotent `200`, no state change.
  - On repeated failures up to configured max retry attempts, application escalates to `flagged_for_review`.
  - Timeout sweep: queued disbursements older than configured timeout are auto-flagged for manual review.

### Admin endpoints (HTTP Basic)
- `GET /admin/applications?status=...`
- `GET /admin/applications/{id}`
- `POST /admin/applications/{id}/review`
  - Body: `{"action":"approve|deny|partially_approve","note":"..." }`
  - `approve` and `partially_approve` are queued for disbursement.

Credentials are configured in `config.json` under `admin_auth`.

## Webhook Simulator

Run:

```bash
python simulate_disbursement.py --application-id <APP_ID> --mode all
```

Modes:
- `success`
- `failure`
- `replay`
- `all` (runs all three)

## Tradeoffs

- SQLite keeps the implementation compact and easy to run locally, but is not intended for high write concurrency.
- State is persisted as immutable snapshots (`score_breakdown_json` + applicant inputs) to avoid re-scoring historical records under changed policies.
- Timeout/retry escalation is implemented as in-request sweep logic for local simplicity. Production would move this to scheduled workers.
