from __future__ import annotations

import json
import secrets
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.database import (
    assert_not_duplicate_application,
    assert_transaction_id_not_replayed,
    db_session,
    fetch_application,
    fetch_applications,
    fetch_audit_logs_for_application,
    fetch_disbursement_timeout_candidates,
    init_db,
    insert_application,
    insert_audit_log,
    mark_disbursement_queued,
    record_disbursement_failure,
    record_disbursement_success,
    update_application_review,
    update_application_score,
    update_manual_review_reason,
    utc_now_iso,
)
from app.exceptions import (
    ApplicationNotFoundError,
    DuplicateApplicationError,
    InvalidStateTransitionError,
    WebhookReplayError,
)
from app.schemas import (
    AdminApplicationDetailResponse,
    AdminApplicationsResponse,
    AdminReviewRequest,
    ApplicationCreateRequest,
    ApplicationResponse,
    AuditLogResponse,
    DisbursementWebhookRequest,
    DisbursementWebhookResponse,
)
from app.scoring import (
    calculate_score,
    decision_from_score,
    documents_missing,
    load_scoring_config,
    serialize_breakdown,
)
from app.state_machine import transition_application

app = FastAPI(title="AI-Powered Loan Application Processor")
security = HTTPBasic()


def _from_db_bool(value: int | None) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _parse_breakdown(value: str | None) -> dict[str, dict[str, int | bool | str]]:
    if value is None:
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        return parsed
    return {}


def _build_application_response(row: dict) -> ApplicationResponse:
    return ApplicationResponse(
        id=row["id"],
        applicant_name=row["applicant_name"],
        email=row["email"],
        loan_amount=row["loan_amount"],
        stated_monthly_income=row["stated_monthly_income"],
        employment_status=row["employment_status"],
        documented_monthly_income=row["documented_monthly_income"],
        bank_ending_balance=row["bank_ending_balance"],
        bank_has_overdrafts=_from_db_bool(row["bank_has_overdrafts"]),
        bank_has_consistent_deposits=_from_db_bool(row["bank_has_consistent_deposits"]),
        monthly_withdrawals=row["monthly_withdrawals"],
        monthly_deposits=row["monthly_deposits"],
        status=row["status"],
        score=row["score"],
        score_breakdown=_parse_breakdown(row.get("score_breakdown_json")),
        created_at=row["created_at"],
        review_note=row["review_note"],
        reviewed_by=row["reviewed_by"],
        reviewed_at=row["reviewed_at"],
        disbursement_queued_at=row["disbursement_queued_at"],
        disbursement_attempt_count=int(row.get("disbursement_attempt_count") or 0),
        last_disbursement_webhook_at=row["last_disbursement_webhook_at"],
        manual_review_reason=row["manual_review_reason"],
    )


def _build_audit_log_response(row: dict) -> AuditLogResponse:
    return AuditLogResponse(
        id=row["id"],
        application_id=row["application_id"],
        transaction_id=row["transaction_id"],
        status=row["status"],
        webhook_timestamp=row["webhook_timestamp"],
        created_at=row["created_at"],
    )


def _run_disbursement_timeout_sweep(connection) -> None:
    config = load_scoring_config()
    stale_rows = fetch_disbursement_timeout_candidates(
        connection, config.webhook.timeout_minutes
    )
    for stale_row in stale_rows:
        application_id = stale_row["id"]
        transition_application(connection, application_id, "flagged_for_review")
        update_manual_review_reason(
            connection,
            application_id,
            "no disbursement webhook received before configured timeout",
        )


def _require_admin(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    config = load_scoring_config()
    username_match = secrets.compare_digest(credentials.username, config.admin_auth.username)
    password_match = secrets.compare_digest(credentials.password, config.admin_auth.password)
    if not username_match or not password_match:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid admin credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def _fetch_existing_application_or_raise(connection, application_id: str) -> dict:
    row = fetch_application(connection, application_id)
    if row is None:
        raise ApplicationNotFoundError(f"Application {application_id} was not found")
    return dict(row)


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.exception_handler(InvalidStateTransitionError)
async def invalid_transition_handler(
    request: Request, exc: InvalidStateTransitionError
) -> JSONResponse:
    del request
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(DuplicateApplicationError)
async def duplicate_application_handler(
    request: Request, exc: DuplicateApplicationError
) -> JSONResponse:
    del request
    return JSONResponse(
        status_code=409,
        content={
            "detail": str(exc),
            "original_application_id": exc.original_application_id,
        },
    )


@app.exception_handler(ApplicationNotFoundError)
async def application_not_found_handler(
    request: Request, exc: ApplicationNotFoundError
) -> JSONResponse:
    del request
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(WebhookReplayError)
async def webhook_replay_handler(request: Request, exc: WebhookReplayError) -> JSONResponse:
    del request
    return JSONResponse(
        status_code=200,
        content={"message": "duplicate webhook ignored", "detail": str(exc)},
    )


@app.post("/applications", response_model=ApplicationResponse)
def submit_application(payload: ApplicationCreateRequest) -> ApplicationResponse:
    config = load_scoring_config()
    application_id = str(uuid4())
    created_at = utc_now_iso()

    with db_session() as connection:
        _run_disbursement_timeout_sweep(connection)
        assert_not_duplicate_application(connection, payload.email, payload.loan_amount)

        insert_application(
            connection,
            {
                "id": application_id,
                "applicant_name": payload.applicant_name,
                "email": payload.email,
                "loan_amount": payload.loan_amount,
                "stated_monthly_income": payload.stated_monthly_income,
                "employment_status": payload.employment_status,
                "documented_monthly_income": payload.documented_monthly_income,
                "bank_ending_balance": payload.bank_ending_balance,
                "bank_has_overdrafts": payload.bank_has_overdrafts,
                "bank_has_consistent_deposits": payload.bank_has_consistent_deposits,
                "monthly_withdrawals": payload.monthly_withdrawals,
                "monthly_deposits": payload.monthly_deposits,
                "status": "submitted",
                "score": 0,
                "score_breakdown_json": "{}",
                "review_note": None,
                "reviewed_by": None,
                "reviewed_at": None,
                "disbursement_queued_at": None,
                "disbursement_attempt_count": 0,
                "last_disbursement_webhook_at": None,
                "manual_review_reason": None,
                "created_at": created_at,
            },
        )

        transition_application(connection, application_id, "processing")

        score, breakdown = calculate_score(
            stated_monthly_income=payload.stated_monthly_income,
            documented_monthly_income=payload.documented_monthly_income,
            employment_status=payload.employment_status,
            bank_ending_balance=payload.bank_ending_balance,
            bank_has_overdrafts=payload.bank_has_overdrafts,
            bank_has_consistent_deposits=payload.bank_has_consistent_deposits,
            monthly_withdrawals=payload.monthly_withdrawals,
            monthly_deposits=payload.monthly_deposits,
            loan_amount=payload.loan_amount,
            config=config,
        )
        serialized_breakdown = serialize_breakdown(breakdown)
        update_application_score(
            connection, application_id, score, json.dumps(serialized_breakdown, sort_keys=True)
        )

        has_missing_documents = documents_missing(
            documented_monthly_income=payload.documented_monthly_income,
            bank_ending_balance=payload.bank_ending_balance,
            bank_has_overdrafts=payload.bank_has_overdrafts,
            bank_has_consistent_deposits=payload.bank_has_consistent_deposits,
            monthly_withdrawals=payload.monthly_withdrawals,
            monthly_deposits=payload.monthly_deposits,
        )
        decision = decision_from_score(
            score, config, has_missing_documents=has_missing_documents
        )
        transition_application(connection, application_id, decision)

        if decision == "approved":
            transition_application(connection, application_id, "disbursement_queued")
            mark_disbursement_queued(connection, application_id, utc_now_iso())

        row = _fetch_existing_application_or_raise(connection, application_id)
        return _build_application_response(row)


@app.post("/webhook/disbursement", response_model=DisbursementWebhookResponse)
def process_disbursement_webhook(
    payload: DisbursementWebhookRequest,
) -> DisbursementWebhookResponse:
    config = load_scoring_config()
    audit_log_id = str(uuid4())
    received_at = utc_now_iso()
    target_state = "disbursed" if payload.status == "success" else "disbursement_failed"

    with db_session() as connection:
        _run_disbursement_timeout_sweep(connection)
        assert_transaction_id_not_replayed(connection, payload.transaction_id)

        insert_audit_log(
            connection=connection,
            audit_id=audit_log_id,
            application_id=payload.application_id,
            transaction_id=payload.transaction_id,
            status=payload.status,
            webhook_timestamp=payload.timestamp.isoformat(),
            created_at=received_at,
        )

        existing_application = _fetch_existing_application_or_raise(
            connection, payload.application_id
        )
        if existing_application["status"] == "disbursement_failed":
            transition_application(connection, payload.application_id, "disbursement_queued")
            mark_disbursement_queued(connection, payload.application_id, received_at)

        transition_application(connection, payload.application_id, target_state)

        final_status = target_state
        if payload.status == "success":
            record_disbursement_success(connection, payload.application_id, received_at)
        else:
            attempts = record_disbursement_failure(connection, payload.application_id, received_at)
            if attempts >= config.webhook.max_retry_attempts:
                transition_application(connection, payload.application_id, "flagged_for_review")
                update_manual_review_reason(
                    connection,
                    payload.application_id,
                    "disbursement failed for max configured retry attempts",
                )
                final_status = "flagged_for_review"

    return DisbursementWebhookResponse(
        application_id=payload.application_id,
        transaction_id=payload.transaction_id,
        status=final_status,
        audit_log_id=audit_log_id,
    )


@app.get("/admin/applications", response_model=AdminApplicationsResponse)
def list_applications(
    status: str | None = Query(default=None),
    reviewer: str = Depends(_require_admin),
) -> AdminApplicationsResponse:
    del reviewer
    with db_session() as connection:
        _run_disbursement_timeout_sweep(connection)
        rows = fetch_applications(connection, status=status)
        return AdminApplicationsResponse(
            applications=[_build_application_response(dict(row)) for row in rows]
        )


@app.get(
    "/admin/applications/{application_id}",
    response_model=AdminApplicationDetailResponse,
)
def get_application_detail(
    application_id: str,
    reviewer: str = Depends(_require_admin),
) -> AdminApplicationDetailResponse:
    del reviewer
    with db_session() as connection:
        _run_disbursement_timeout_sweep(connection)
        application = _fetch_existing_application_or_raise(connection, application_id)
        audit_logs = fetch_audit_logs_for_application(connection, application_id)
        return AdminApplicationDetailResponse(
            application=_build_application_response(application),
            audit_logs=[_build_audit_log_response(dict(row)) for row in audit_logs],
        )


@app.post(
    "/admin/applications/{application_id}/review",
    response_model=AdminApplicationDetailResponse,
)
def review_application(
    application_id: str,
    payload: AdminReviewRequest,
    reviewer: str = Depends(_require_admin),
) -> AdminApplicationDetailResponse:
    action_to_state = {
        "approve": "approved",
        "deny": "denied",
        "partially_approve": "partially_approved",
    }
    target_state = action_to_state[payload.action]

    with db_session() as connection:
        _run_disbursement_timeout_sweep(connection)
        existing_application = _fetch_existing_application_or_raise(connection, application_id)
        if existing_application["status"] != "flagged_for_review":
            raise InvalidStateTransitionError(
                "Manual review is only allowed from flagged_for_review"
            )
        transition_application(connection, application_id, target_state)
        review_timestamp = utc_now_iso()
        update_application_review(
            connection,
            application_id,
            note=payload.note,
            reviewed_by=reviewer,
            reviewed_at=review_timestamp,
        )

        if target_state in {"approved", "partially_approved"}:
            transition_application(connection, application_id, "disbursement_queued")
            mark_disbursement_queued(connection, application_id, review_timestamp)

        application = _fetch_existing_application_or_raise(connection, application_id)
        audit_logs = fetch_audit_logs_for_application(connection, application_id)
        return AdminApplicationDetailResponse(
            application=_build_application_response(application),
            audit_logs=[_build_audit_log_response(dict(row)) for row in audit_logs],
        )
