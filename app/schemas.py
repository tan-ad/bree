from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    email: str = Field(min_length=3, max_length=320)
    loan_amount: int = Field(gt=0)
    stated_income: int = Field(gt=0)
    documented_income: int = Field(gt=0)
    bank_ending_balance: int = Field(ge=0)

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
    email: str
    loan_amount: int
    stated_income: int
    documented_income: int
    bank_ending_balance: int
    status: str
    score: int
    created_at: str


class DisbursementWebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    application_id: str = Field(min_length=1)
    transaction_id: str = Field(min_length=1)
    status: Literal["success", "failed"]


class DisbursementWebhookResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: str
    transaction_id: str
    status: str
    audit_log_id: str

