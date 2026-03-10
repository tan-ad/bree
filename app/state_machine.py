from __future__ import annotations

import sqlite3

from app.exceptions import ApplicationNotFoundError, InvalidStateTransitionError

VALID_TRANSITIONS: dict[str, list[str]] = {
    "submitted": ["processing"],
    "processing": ["approved", "denied", "flagged_for_review"],
    "flagged_for_review": ["approved", "denied", "partially_approved"],
    "approved": ["disbursement_queued"],
    "partially_approved": ["disbursement_queued"],
    "disbursement_queued": ["disbursed", "disbursement_failed", "flagged_for_review"],
    "disbursement_failed": ["disbursement_queued", "flagged_for_review"],
}


def transition_application(
    connection: sqlite3.Connection, application_id: str, new_status: str
) -> str:
    row = connection.execute(
        "SELECT status FROM applications WHERE id = ?",
        (application_id,),
    ).fetchone()
    if row is None:
        raise ApplicationNotFoundError(f"Application {application_id} was not found")

    current_status = row["status"]
    allowed_statuses = VALID_TRANSITIONS.get(current_status, [])
    if new_status not in allowed_statuses:
        raise InvalidStateTransitionError(
            f"Invalid transition: {current_status} -> {new_status}"
        )

    connection.execute(
        "UPDATE applications SET status = ? WHERE id = ?",
        (new_status, application_id),
    )
    return new_status
