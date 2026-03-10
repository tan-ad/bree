from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    applicant_name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    loan_amount: int = Field(gt=0)
    stated_monthly_income: int = Field(gt=0)
    employment_status: Literal["employed", "self-employed", "unemployed"]
    documented_monthly_income: int | None = Field(default=None, gt=0)
    bank_ending_balance: int | None = Field(default=None, ge=0)
    bank_has_overdrafts: bool | None = None
    bank_has_consistent_deposits: bool | None = None
    monthly_withdrawals: int | None = Field(default=None, ge=0)
    monthly_deposits: int | None = Field(default=None, ge=0)

    @field_validator("applicant_name")
    @classmethod
    def validate_applicant_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("applicant_name must not be blank")
        return normalized

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
            raise ValueError("email must be a valid address")
        return normalized


class ApplicationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    applicant_name: str
    email: str
    loan_amount: int
    stated_monthly_income: int
    employment_status: str
    documented_monthly_income: int | None
    bank_ending_balance: int | None
    bank_has_overdrafts: bool | None
    bank_has_consistent_deposits: bool | None
    monthly_withdrawals: int | None
    monthly_deposits: int | None
    status: str
    score: int
    score_breakdown: dict[str, dict[str, Any]]
    created_at: str
    review_note: str | None = None
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    disbursement_queued_at: str | None = None
    disbursement_attempt_count: int
    last_disbursement_webhook_at: str | None = None
    manual_review_reason: str | None = None


class DisbursementWebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str = Field(min_length=1)
    transaction_id: str = Field(min_length=1)
    status: Literal["success", "failed"]
    timestamp: datetime


class DisbursementWebhookResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str
    transaction_id: str
    status: str
    audit_log_id: str


class AdminApplicationsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applications: list[ApplicationResponse]


class AdminReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["approve", "deny", "partially_approve"]
    note: str = Field(min_length=1, max_length=4000)


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    application_id: str
    transaction_id: str
    status: str
    webhook_timestamp: str
    created_at: str


class AdminApplicationDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application: ApplicationResponse
    audit_logs: list[AuditLogResponse]
