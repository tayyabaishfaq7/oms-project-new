"""Domain errors: business-rule violations that the API turns into clean HTTP responses."""
from sqlalchemy.exc import IntegrityError


class RuleError(Exception):
    """A business rule blocked the action (HTTP 409 by default); the message is shown to the user."""

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class NotFound(RuleError):
    """Row missing OR belongs to another library: both look identical to the caller (HTTP 404)."""

    def __init__(self, what: str = "Record"):
        super().__init__(f"{what} not found", 404)


def commit_or_conflict(db, message: str) -> None:
    """Commit; a unique/foreign-key violation becomes a clean 409 with a human message instead of a 500."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise RuleError(message) from exc


def flush_or_conflict(db, message: str) -> None:
    """Flush pending rows; a unique violation becomes a clean 409 (same idea as commit_or_conflict)."""
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise RuleError(message) from exc
