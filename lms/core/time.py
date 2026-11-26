"""Time helpers: store UTC, but compute 'today' and due dates in the library's local timezone (Asia/Karachi)."""
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from lms.config import settings


def now_utc() -> datetime:
    """Current UTC time as a naive datetime (naive UTC is what every DateTime column stores)."""
    return datetime.now(UTC).replace(tzinfo=None)


def local_today() -> date:
    """Today's date in the configured local timezone (used for loans, due dates, overdue checks)."""
    return datetime.now(ZoneInfo(settings.timezone)).date()


def to_local_date(value: datetime) -> date:
    """Convert a naive UTC datetime to a local calendar date."""
    return value.replace(tzinfo=UTC).astimezone(ZoneInfo(settings.timezone)).date()
