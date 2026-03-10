from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Generator

from app.exceptions import DuplicateApplicationError, WebhookReplayError

DATABASE_PATH = "loan_processor.db"
APPLICATION_REQUIRED_COLUMNS = {
    "id",
    "applicant_name",
    "email",
    "loan_amount",
    "stated_monthly_income",
    "employment_status",
    "documented_monthly_income",
    "bank_ending_balance",
    "bank_has_overdrafts",
    "bank_has_consistent_deposits",
    "monthly_withdrawals",
    "monthly_deposits",
    "status",
    "score",
    "score_breakdown_json",
    "review_note",
    "reviewed_by",
    "reviewed_at",
    "disbursement_queued_at",
    "disbursement_attempt_count",
    "last_disbursement_webhook_at",
    "manual_review_reason",
    "created_at",
}
AUDIT_REQUIRED_COLUMNS = {
    "id",
    "application_id",
    "transaction_id",
    "status",
    "webhook_timestamp",
    "created_at",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def cutoff_iso(minutes: int) -> str:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return cutoff.isoformat()


def create_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def db_session() -> Generator[sqlite3.Connection, None, None]:
    connection = create_connection()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        """
        SELECT name
        FROM sqlite_master
        WHERE type = 'table' AND name = ?
        LIMIT 1
        """,
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    rows = connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def _to_db_bool(value: bool | None) -> int | None:
    if value is None:
        return None
    return 1 if value else 0


def _create_applications_table(
    connection: sqlite3.Connection, table_name: str = "applications"
) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            id TEXT PRIMARY KEY,
            applicant_name TEXT NOT NULL,
            email TEXT NOT NULL,
            loan_amount INTEGER NOT NULL,
            stated_monthly_income INTEGER NOT NULL,
            employment_status TEXT NOT NULL
                CHECK(employment_status IN ('employed', 'self-employed', 'unemployed')),
            documented_monthly_income INTEGER,
            bank_ending_balance INTEGER,
            bank_has_overdrafts INTEGER
                CHECK(bank_has_overdrafts IN (0, 1) OR bank_has_overdrafts IS NULL),
            bank_has_consistent_deposits INTEGER
                CHECK(
                    bank_has_consistent_deposits IN (0, 1)
                    OR bank_has_consistent_deposits IS NULL
                ),
            monthly_withdrawals INTEGER,
            monthly_deposits INTEGER,
            status TEXT NOT NULL,
            score INTEGER NOT NULL,
            score_breakdown_json TEXT NOT NULL,
            review_note TEXT,
            reviewed_by TEXT,
            reviewed_at TEXT,
            disbursement_queued_at TEXT,
            disbursement_attempt_count INTEGER NOT NULL DEFAULT 0,
            last_disbursement_webhook_at TEXT,
            manual_review_reason TEXT,
            created_at TEXT NOT NULL
        )
        """
    )


def _create_audit_logs_table(connection: sqlite3.Connection, table_name: str = "audit_logs") -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            id TEXT PRIMARY KEY,
            application_id TEXT NOT NULL,
            transaction_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('success', 'failed')),
            webhook_timestamp TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(application_id) REFERENCES applications(id)
        )
        """
    )


def _migrate_applications_table(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = OFF")
    _create_applications_table(connection, table_name="applications_new")
    rows = connection.execute("SELECT * FROM applications").fetchall()
    for row in rows:
        legacy = dict(row)
        connection.execute(
            """
            INSERT INTO applications_new (
                id,
                applicant_name,
                email,
                loan_amount,
                stated_monthly_income,
                employment_status,
                documented_monthly_income,
                bank_ending_balance,
                bank_has_overdrafts,
                bank_has_consistent_deposits,
                monthly_withdrawals,
                monthly_deposits,
                status,
                score,
                score_breakdown_json,
                review_note,
                reviewed_by,
                reviewed_at,
                disbursement_queued_at,
                disbursement_attempt_count,
                last_disbursement_webhook_at,
                manual_review_reason,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                legacy["id"],
                legacy.get("applicant_name") or legacy.get("email") or "unknown",
                legacy["email"],
                legacy["loan_amount"],
                legacy.get("stated_monthly_income", legacy.get("stated_income", 1)),
                legacy.get("employment_status") or "unemployed",
                legacy.get("documented_monthly_income", legacy.get("documented_income")),
                legacy.get("bank_ending_balance"),
                legacy.get("bank_has_overdrafts"),
                legacy.get("bank_has_consistent_deposits"),
                legacy.get("monthly_withdrawals"),
                legacy.get("monthly_deposits"),
                legacy.get("status") or "submitted",
                legacy.get("score") if legacy.get("score") is not None else 0,
                legacy.get("score_breakdown_json") or "{}",
                legacy.get("review_note"),
                legacy.get("reviewed_by"),
                legacy.get("reviewed_at"),
                legacy.get("disbursement_queued_at"),
                legacy.get("disbursement_attempt_count") or 0,
                legacy.get("last_disbursement_webhook_at"),
                legacy.get("manual_review_reason"),
                legacy.get("created_at") or utc_now_iso(),
            ),
        )
    connection.execute("DROP TABLE applications")
    connection.execute("ALTER TABLE applications_new RENAME TO applications")
    connection.execute("PRAGMA foreign_keys = ON")


def _migrate_audit_logs_table(connection: sqlite3.Connection) -> None:
    _create_audit_logs_table(connection, table_name="audit_logs_new")
    rows = connection.execute("SELECT * FROM audit_logs").fetchall()
    for row in rows:
        legacy = dict(row)
        created_at = legacy.get("created_at") or utc_now_iso()
        connection.execute(
            """
            INSERT INTO audit_logs_new (
                id,
                application_id,
                transaction_id,
                status,
                webhook_timestamp,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                legacy["id"],
                legacy["application_id"],
                legacy["transaction_id"],
                legacy["status"],
                legacy.get("webhook_timestamp") or created_at,
                created_at,
            ),
        )
    connection.execute("DROP TABLE audit_logs")
    connection.execute("ALTER TABLE audit_logs_new RENAME TO audit_logs")


def init_db() -> None:
    with db_session() as connection:
        if not _table_exists(connection, "applications"):
            _create_applications_table(connection)
        elif not APPLICATION_REQUIRED_COLUMNS.issubset(_table_columns(connection, "applications")):
            _migrate_applications_table(connection)

        if not _table_exists(connection, "audit_logs"):
            _create_audit_logs_table(connection)
        elif not AUDIT_REQUIRED_COLUMNS.issubset(_table_columns(connection, "audit_logs")):
            _migrate_audit_logs_table(connection)

        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_logs_transaction_id
            ON audit_logs(transaction_id)
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_duplicate_lookup
            ON applications(email, loan_amount, created_at)
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_applications_status
            ON applications(status)
            """
        )


def fetch_recent_duplicate_application(
    connection: sqlite3.Connection, email: str, loan_amount: int
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT id
        FROM applications
        WHERE email = ? AND loan_amount = ? AND created_at > ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (email, loan_amount, cutoff_iso(5)),
    ).fetchone()


def assert_not_duplicate_application(
    connection: sqlite3.Connection, email: str, loan_amount: int
) -> None:
    row = fetch_recent_duplicate_application(connection, email, loan_amount)
    if row is not None:
        raise DuplicateApplicationError(
            "Duplicate application: same email/loan amount in 5-minute window",
            original_application_id=row["id"],
        )


def assert_transaction_id_not_replayed(
    connection: sqlite3.Connection, transaction_id: str
) -> None:
    row = connection.execute(
        "SELECT id FROM audit_logs WHERE transaction_id = ? LIMIT 1",
        (transaction_id,),
    ).fetchone()
    if row is not None:
        raise WebhookReplayError(
            f"Webhook replay ignored for transaction_id={transaction_id}"
        )


def insert_application(connection: sqlite3.Connection, application_row: dict[str, Any]) -> None:
    connection.execute(
        """
        INSERT INTO applications (
            id,
            applicant_name,
            email,
            loan_amount,
            stated_monthly_income,
            employment_status,
            documented_monthly_income,
            bank_ending_balance,
            bank_has_overdrafts,
            bank_has_consistent_deposits,
            monthly_withdrawals,
            monthly_deposits,
            status,
            score,
            score_breakdown_json,
            review_note,
            reviewed_by,
            reviewed_at,
            disbursement_queued_at,
            disbursement_attempt_count,
            last_disbursement_webhook_at,
            manual_review_reason,
            created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            application_row["id"],
            application_row["applicant_name"],
            application_row["email"],
            application_row["loan_amount"],
            application_row["stated_monthly_income"],
            application_row["employment_status"],
            application_row["documented_monthly_income"],
            application_row["bank_ending_balance"],
            _to_db_bool(application_row["bank_has_overdrafts"]),
            _to_db_bool(application_row["bank_has_consistent_deposits"]),
            application_row["monthly_withdrawals"],
            application_row["monthly_deposits"],
            application_row["status"],
            application_row["score"],
            application_row["score_breakdown_json"],
            application_row["review_note"],
            application_row["reviewed_by"],
            application_row["reviewed_at"],
            application_row["disbursement_queued_at"],
            application_row["disbursement_attempt_count"],
            application_row["last_disbursement_webhook_at"],
            application_row["manual_review_reason"],
            application_row["created_at"],
        ),
    )


def update_application_score(
    connection: sqlite3.Connection, application_id: str, score: int, score_breakdown_json: str
) -> None:
    connection.execute(
        """
        UPDATE applications
        SET score = ?, score_breakdown_json = ?
        WHERE id = ?
        """,
        (score, score_breakdown_json, application_id),
    )


def mark_disbursement_queued(
    connection: sqlite3.Connection, application_id: str, queued_at: str
) -> None:
    connection.execute(
        """
        UPDATE applications
        SET disbursement_queued_at = ?, manual_review_reason = NULL
        WHERE id = ?
        """,
        (queued_at, application_id),
    )


def update_application_review(
    connection: sqlite3.Connection,
    application_id: str,
    note: str,
    reviewed_by: str,
    reviewed_at: str,
) -> None:
    connection.execute(
        """
        UPDATE applications
        SET review_note = ?, reviewed_by = ?, reviewed_at = ?, manual_review_reason = NULL
        WHERE id = ?
        """,
        (note, reviewed_by, reviewed_at, application_id),
    )


def record_disbursement_success(
    connection: sqlite3.Connection, application_id: str, webhook_received_at: str
) -> None:
    connection.execute(
        """
        UPDATE applications
        SET last_disbursement_webhook_at = ?
        WHERE id = ?
        """,
        (webhook_received_at, application_id),
    )


def record_disbursement_failure(
    connection: sqlite3.Connection, application_id: str, webhook_received_at: str
) -> int:
    connection.execute(
        """
        UPDATE applications
        SET disbursement_attempt_count = disbursement_attempt_count + 1,
            last_disbursement_webhook_at = ?
        WHERE id = ?
        """,
        (webhook_received_at, application_id),
    )
    row = connection.execute(
        """
        SELECT disbursement_attempt_count
        FROM applications
        WHERE id = ?
        """,
        (application_id,),
    ).fetchone()
    return int(row["disbursement_attempt_count"]) if row is not None else 0


def update_manual_review_reason(
    connection: sqlite3.Connection, application_id: str, reason: str
) -> None:
    connection.execute(
        """
        UPDATE applications
        SET manual_review_reason = ?
        WHERE id = ?
        """,
        (reason, application_id),
    )


def insert_audit_log(
    connection: sqlite3.Connection,
    audit_id: str,
    application_id: str,
    transaction_id: str,
    status: str,
    webhook_timestamp: str,
    created_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO audit_logs (
            id,
            application_id,
            transaction_id,
            status,
            webhook_timestamp,
            created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (audit_id, application_id, transaction_id, status, webhook_timestamp, created_at),
    )


def fetch_application(connection: sqlite3.Connection, application_id: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM applications WHERE id = ?",
        (application_id,),
    ).fetchone()


def fetch_applications(
    connection: sqlite3.Connection, status: str | None = None
) -> list[sqlite3.Row]:
    if status is None:
        rows = connection.execute(
            "SELECT * FROM applications ORDER BY created_at DESC"
        ).fetchall()
        return list(rows)
    rows = connection.execute(
        "SELECT * FROM applications WHERE status = ? ORDER BY created_at DESC",
        (status,),
    ).fetchall()
    return list(rows)


def fetch_audit_logs_for_application(
    connection: sqlite3.Connection, application_id: str
) -> list[sqlite3.Row]:
    rows = connection.execute(
        """
        SELECT *
        FROM audit_logs
        WHERE application_id = ?
        ORDER BY created_at ASC
        """,
        (application_id,),
    ).fetchall()
    return list(rows)


def fetch_disbursement_timeout_candidates(
    connection: sqlite3.Connection, timeout_minutes: int
) -> list[sqlite3.Row]:
    cutoff = cutoff_iso(timeout_minutes)
    rows = connection.execute(
        """
        SELECT id
        FROM applications
        WHERE status = 'disbursement_queued'
          AND disbursement_queued_at IS NOT NULL
          AND disbursement_queued_at < ?
        """,
        (cutoff,),
    ).fetchall()
    return list(rows)
