from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.database import (
    assert_not_duplicate_application,
    assert_transaction_id_not_replayed,
    db_session,
    fetch_application,
    init_db,
    insert_application,
    insert_audit_log,
    update_application_score,
    utc_now_iso,
)
from app.exceptions import (
    ApplicationNotFoundError,
    DuplicateApplicationError,
    InvalidStateTransitionError,
    WebhookReplayError,
)
from app.schemas import (
    ApplicationCreateRequest,
    ApplicationResponse,
    DisbursementWebhookRequest,
    DisbursementWebhookResponse,
)
from app.scoring import calculate_score, decision_from_score, load_scoring_config
from app.state_machine import transition_application

app = FastAPI(title="AI-Powered Loan Application Processor")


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
    return JSONResponse(status_code=409, content={"detail": str(exc)})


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
        assert_not_duplicate_application(connection, payload.email, payload.loan_amount)

        insert_application(
            connection,
            {
                "id": application_id,
                "email": payload.email,
                "loan_amount": payload.loan_amount,
                "stated_income": payload.stated_income,
                "documented_income": payload.documented_income,
                "bank_ending_balance": payload.bank_ending_balance,
                "status": "submitted",
                "score": 0,
                "created_at": created_at,
            },
        )

        transition_application(connection, application_id, "processing")

        score = calculate_score(
            stated_income=payload.stated_income,
            documented_income=payload.documented_income,
            bank_ending_balance=payload.bank_ending_balance,
            loan_amount=payload.loan_amount,
            config=config,
        )
        update_application_score(connection, application_id, score)

        decision = decision_from_score(score, config)
        transition_application(connection, application_id, decision)

        final_status = decision
        if decision == "approved":
            final_status = transition_application(
                connection, application_id, "disbursement_queued"
            )

        row = fetch_application(connection, application_id)
        if row is None:
            raise ApplicationNotFoundError(f"Application {application_id} was not found")

        return ApplicationResponse(
            id=row["id"],
            email=row["email"],
            loan_amount=row["loan_amount"],
            stated_income=row["stated_income"],
            documented_income=row["documented_income"],
            bank_ending_balance=row["bank_ending_balance"],
            status=final_status,
            score=row["score"],
            created_at=row["created_at"],
        )


@app.post("/webhook/disbursement", response_model=DisbursementWebhookResponse)
def process_disbursement_webhook(
    payload: DisbursementWebhookRequest,
) -> DisbursementWebhookResponse:
    audit_log_id = str(uuid4())
    created_at = utc_now_iso()
    target_state = "disbursed" if payload.status == "success" else "disbursement_failed"

    with db_session() as connection:
        assert_transaction_id_not_replayed(connection, payload.transaction_id)

        insert_audit_log(
            connection=connection,
            audit_id=audit_log_id,
            application_id=payload.application_id,
            transaction_id=payload.transaction_id,
            status=payload.status,
            created_at=created_at,
        )

        transition_application(connection, payload.application_id, target_state)

    return DisbursementWebhookResponse(
        application_id=payload.application_id,
        transaction_id=payload.transaction_id,
        status=target_state,
        audit_log_id=audit_log_id,
    )

