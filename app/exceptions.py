class InvalidStateTransitionError(Exception):
    """Raised when an illegal state change is attempted."""


class DuplicateApplicationError(Exception):
    """Raised when the same email/amount is submitted within 5 minutes."""

    def __init__(self, message: str, original_application_id: str | None = None) -> None:
        super().__init__(message)
        self.original_application_id = original_application_id


class WebhookReplayError(Exception):
    """Raised when a webhook transaction_id has already been processed."""


class ApplicationNotFoundError(Exception):
    """Raised when an application id does not exist."""
