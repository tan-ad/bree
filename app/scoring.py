from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

CONFIG_PATH = Path("config.json")
EmploymentStatus = Literal["employed", "self-employed", "unemployed"]


@dataclass(frozen=True)
class WebhookConfig:
    timeout_minutes: int
    max_retry_attempts: int


@dataclass(frozen=True)
class AdminAuthConfig:
    username: str
    password: str


@dataclass(frozen=True)
class ScoringConfig:
    income_verification_weight: int
    income_level_weight: int
    account_stability_weight: int
    employment_status_weight: int
    debt_to_income_weight: int
    approval_threshold: int
    review_min_threshold: int
    income_tolerance_ratio: float
    income_level_multiplier: float
    debt_to_income_max_ratio: float
    employed_points_multiplier: float
    self_employed_points_multiplier: float
    unemployed_points_multiplier: float
    require_manual_review_when_documents_missing: bool
    webhook: WebhookConfig
    admin_auth: AdminAuthConfig


@dataclass(frozen=True)
class ScoreFactor:
    points: int
    max_points: int
    passed: bool
    reason: str


def load_scoring_config() -> ScoringConfig:
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    weights = raw["weights"]
    thresholds = raw["thresholds"]
    rules = raw["rules"]
    webhook = raw["webhook"]
    admin_auth = raw["admin_auth"]
    employment_multiplier = rules["employment_points_multiplier"]

    return ScoringConfig(
        income_verification_weight=int(weights["income_verification"]),
        income_level_weight=int(weights["income_level"]),
        account_stability_weight=int(weights["account_stability"]),
        employment_status_weight=int(weights["employment_status"]),
        debt_to_income_weight=int(weights["debt_to_income"]),
        approval_threshold=int(thresholds["approval"]),
        review_min_threshold=int(thresholds["review_min"]),
        income_tolerance_ratio=float(rules["income_tolerance_ratio"]),
        income_level_multiplier=float(rules["income_level_multiplier"]),
        debt_to_income_max_ratio=float(rules["debt_to_income_max_ratio"]),
        employed_points_multiplier=float(employment_multiplier["employed"]),
        self_employed_points_multiplier=float(employment_multiplier["self-employed"]),
        unemployed_points_multiplier=float(employment_multiplier["unemployed"]),
        require_manual_review_when_documents_missing=bool(
            rules["require_manual_review_when_documents_missing"]
        ),
        webhook=WebhookConfig(
            timeout_minutes=int(webhook["timeout_minutes"]),
            max_retry_attempts=int(webhook["max_retry_attempts"]),
        ),
        admin_auth=AdminAuthConfig(
            username=str(admin_auth["username"]),
            password=str(admin_auth["password"]),
        ),
    )


def _employment_points_multiplier(
    employment_status: EmploymentStatus, config: ScoringConfig
) -> float:
    mapping = {
        "employed": config.employed_points_multiplier,
        "self-employed": config.self_employed_points_multiplier,
        "unemployed": config.unemployed_points_multiplier,
    }
    return mapping[employment_status]


def documents_missing(
    *,
    documented_monthly_income: int | None,
    bank_ending_balance: int | None,
    bank_has_overdrafts: bool | None,
    bank_has_consistent_deposits: bool | None,
    monthly_withdrawals: int | None,
    monthly_deposits: int | None,
) -> bool:
    return all(
        value is None
        for value in (
            documented_monthly_income,
            bank_ending_balance,
            bank_has_overdrafts,
            bank_has_consistent_deposits,
            monthly_withdrawals,
            monthly_deposits,
        )
    )


def calculate_score(
    *,
    stated_monthly_income: int,
    documented_monthly_income: int | None,
    employment_status: EmploymentStatus,
    bank_ending_balance: int | None,
    bank_has_overdrafts: bool | None,
    bank_has_consistent_deposits: bool | None,
    monthly_withdrawals: int | None,
    monthly_deposits: int | None,
    loan_amount: int,
    config: ScoringConfig,
) -> tuple[int, dict[str, ScoreFactor]]:
    score = 0
    breakdown: dict[str, ScoreFactor] = {}

    income_within_tolerance = (
        stated_monthly_income > 0
        and documented_monthly_income is not None
        and abs(stated_monthly_income - documented_monthly_income) / stated_monthly_income
        <= config.income_tolerance_ratio
    )
    income_verification_points = config.income_verification_weight if income_within_tolerance else 0
    score += income_verification_points
    breakdown["income_verification"] = ScoreFactor(
        points=income_verification_points,
        max_points=config.income_verification_weight,
        passed=income_within_tolerance,
        reason="documented income is within tolerance"
        if income_within_tolerance
        else "documented income missing or outside tolerance",
    )

    comparison_income = (
        documented_monthly_income
        if documented_monthly_income is not None
        else stated_monthly_income
    )
    income_level_passed = comparison_income >= (loan_amount * config.income_level_multiplier)
    income_level_points = config.income_level_weight if income_level_passed else 0
    score += income_level_points
    breakdown["income_level"] = ScoreFactor(
        points=income_level_points,
        max_points=config.income_level_weight,
        passed=income_level_passed,
        reason="income is at least the configured multiple of loan amount"
        if income_level_passed
        else "income is below configured multiple of loan amount",
    )

    account_stability_passed = (
        bank_ending_balance is not None
        and bank_ending_balance > 0
        and bank_has_overdrafts is False
        and bank_has_consistent_deposits is True
    )
    account_stability_points = config.account_stability_weight if account_stability_passed else 0
    score += account_stability_points
    breakdown["account_stability"] = ScoreFactor(
        points=account_stability_points,
        max_points=config.account_stability_weight,
        passed=account_stability_passed,
        reason="positive balance, no overdrafts, and consistent deposits"
        if account_stability_passed
        else "account stability evidence is missing or weak",
    )

    employment_multiplier = _employment_points_multiplier(employment_status, config)
    employment_points = round(config.employment_status_weight * employment_multiplier)
    score += employment_points
    breakdown["employment_status"] = ScoreFactor(
        points=employment_points,
        max_points=config.employment_status_weight,
        passed=employment_points > 0,
        reason=f"employment status='{employment_status}'",
    )

    debt_to_income_passed = (
        monthly_withdrawals is not None
        and monthly_deposits is not None
        and monthly_deposits > 0
        and (monthly_withdrawals / monthly_deposits) <= config.debt_to_income_max_ratio
    )
    debt_to_income_points = config.debt_to_income_weight if debt_to_income_passed else 0
    score += debt_to_income_points
    breakdown["debt_to_income"] = ScoreFactor(
        points=debt_to_income_points,
        max_points=config.debt_to_income_weight,
        passed=debt_to_income_passed,
        reason="withdrawals-to-deposits ratio is within allowed max"
        if debt_to_income_passed
        else "withdrawals-to-deposits ratio is missing or too high",
    )

    return score, breakdown


def serialize_breakdown(
    breakdown: dict[str, ScoreFactor],
) -> dict[str, dict[str, int | bool | str]]:
    return {
        name: {
            "points": factor.points,
            "max_points": factor.max_points,
            "passed": factor.passed,
            "reason": factor.reason,
        }
        for name, factor in breakdown.items()
    }


def decision_from_score(
    score: int,
    config: ScoringConfig,
    *,
    has_missing_documents: bool = False,
) -> str:
    if (
        has_missing_documents
        and config.require_manual_review_when_documents_missing
        and score < config.approval_threshold
    ):
        return "flagged_for_review"
    if score >= config.approval_threshold:
        return "approved"
    if score < config.review_min_threshold:
        return "denied"
    return "flagged_for_review"
