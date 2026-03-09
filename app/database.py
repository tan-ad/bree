from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Generator

from app.exceptions import DuplicateApplicationError, WebhookReplayError

DATABASE_PATH = "loan_processor.db"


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


def init_db() -> None:
    with db_session() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS applications (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                loan_amount INTEGER NOT NULL,
                stated_income INTEGER NOT NULL,
                documented_income INTEGER NOT NULL,
                bank_ending_balance INTEGER NOT NULL,
                status TEXT NOT NULL,
                score INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id TEXT PRIMARY KEY,
                application_id TEXT NOT NULL,
                transaction_id TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('success', 'failed')),
                created_at TEXT NOT NULL,
                FOREIGN KEY(application_id) REFERENCES applications(id)
            )
            """
        )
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


def assert_not_duplicate_application(
    connection: sqlite3.Connection, email: str, loan_amount: int
) -> None:
    row = connection.execute(
        """
        SELECT id
        FROM applications
        WHERE email = ? AND loan_amount = ? AND created_at > ?
        LIMIT 1
        """,
        (email, loan_amount, cutoff_iso(5)),
    ).fetchone()
    if row is not None:
        raise DuplicateApplicationError(
            "Duplicate application: same email/loan amount in 5-minute window"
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
            id, email, loan_amount, stated_income, documented_income,
            bank_ending_balance, status, score, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            application_row["id"],
            application_row["email"],
            application_row["loan_amount"],
            application_row["stated_income"],
            application_row["documented_income"],
            application_row["bank_ending_balance"],
            application_row["status"],
            application_row["score"],
            application_row["created_at"],
        ),
    )


def update_application_score(
    connection: sqlite3.Connection, application_id: str, score: int
) -> None:
    connection.execute(
        "UPDATE applications SET score = ? WHERE id = ?",
        (score, application_id),
    )


def insert_audit_log(
    connection: sqlite3.Connection,
    audit_id: str,
    application_id: str,
    transaction_id: str,
    status: str,
    created_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO audit_logs (id, application_id, transaction_id, status, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (audit_id, application_id, transaction_id, status, created_at),
    )


def fetch_application(connection: sqlite3.Connection, application_id: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM applications WHERE id = ?",
        (application_id,),
    ).fetchone()

