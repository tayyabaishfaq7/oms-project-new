"""Fine rules as pure functions: PKR 10 per overdue day (no grace), capped at the book price; lost = price + fee."""
from datetime import date

from lms.config import settings


def days_overdue(due: date, on: date) -> int:
    """Whole days a loan is late on a given date (0 when not late)."""
    return max((on - due).days, 0)


def late_fine(due: date, returned_on: date, price: int) -> int:
    """Late fine: days overdue x daily rate, never above the book price."""
    return min(days_overdue(due, returned_on) * settings.fine_per_day, max(price, 0))


def lost_fine(price: int) -> int:
    """Lost-book fine: the book price plus the fixed handling fee."""
    return max(price, 0) + settings.lost_fee
