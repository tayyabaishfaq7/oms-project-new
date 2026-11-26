"""Login rate limit: after 5 failed attempts for an e-mail within 15 minutes, further logins are refused."""
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lms.config import settings
from lms.core.time import now_utc
from lms.models import LoginAttempt


def recent_failures(db: Session, email: str) -> int:
    """Failed attempts for this e-mail inside the window and after the last successful login."""
    since = now_utc() - timedelta(minutes=settings.login_window_minutes)
    last_ok = db.scalar(select(func.max(LoginAttempt.created_at)).where(LoginAttempt.email == email,
                                                                        LoginAttempt.success.is_(True)))
    if last_ok and last_ok > since:
        since = last_ok
    return db.scalar(select(func.count()).select_from(LoginAttempt).where(
        LoginAttempt.email == email, LoginAttempt.success.is_(False), LoginAttempt.created_at > since)) or 0


def is_locked(db: Session, email: str) -> bool:
    """True when the e-mail has reached the failure limit."""
    return recent_failures(db, email) >= settings.login_max_failures


def record_attempt(db: Session, email: str, success: bool) -> None:
    """Store a login attempt (committed by the caller)."""
    db.add(LoginAttempt(email=email, success=success))
