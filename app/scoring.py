from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = Path("config.json")


@dataclass(frozen=True)
class ScoringConfig:
    income_within_tolerance_weight: int
    healthy_cash_reserve_weight: int
    low_loan_to_income_weight: int
    approval_threshold: int
    denial_threshold: int
    income_tolerance_ratio: float
    cash_reserve_min_ratio: float
    loan_to_income_max_ratio: float


def load_scoring_config() -> ScoringConfig:
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    weights = raw["weights"]
    thresholds = raw["thresholds"]
    rules = raw["rules"]

    return ScoringConfig(
        income_within_tolerance_weight=int(weights["income_within_tolerance"]),
        healthy_cash_reserve_weight=int(weights["healthy_cash_reserve"]),
        low_loan_to_income_weight=int(weights["low_loan_to_income"]),
        approval_threshold=int(thresholds["approval"]),
        denial_threshold=int(thresholds["denial"]),
        income_tolerance_ratio=float(rules["income_tolerance_ratio"]),
        cash_reserve_min_ratio=float(rules["cash_reserve_min_ratio"]),
        loan_to_income_max_ratio=float(rules["loan_to_income_max_ratio"]),
    )


def calculate_score(
    *,
    stated_income: int,
    documented_income: int,
    bank_ending_balance: int,
    loan_amount: int,
    config: ScoringConfig,
) -> int:
    score = 0

    income_within_tolerance = (
        stated_income > 0
        and abs(stated_income - documented_income) / stated_income
        <= config.income_tolerance_ratio
    )
    if income_within_tolerance:
        score += config.income_within_tolerance_weight

    has_cash_reserve = bank_ending_balance >= (loan_amount * config.cash_reserve_min_ratio)
    if has_cash_reserve:
        score += config.healthy_cash_reserve_weight

    low_loan_to_income = (
        documented_income > 0
        and loan_amount <= (documented_income * config.loan_to_income_max_ratio)
    )
    if low_loan_to_income:
        score += config.low_loan_to_income_weight

    return score


def decision_from_score(score: int, config: ScoringConfig) -> str:
    if score >= config.approval_threshold:
        return "approved"
    if score <= config.denial_threshold:
        return "denied"
    return "flagged_for_review"

