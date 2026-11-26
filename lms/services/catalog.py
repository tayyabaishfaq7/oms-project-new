"""Catalogue queries shared by the API and the AI tools: availability of books (copies free, earliest due date)."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lms.models import BookCopy, Loan, Reservation

# Copy states that count as part of the lendable stock.
STOCK_STATES = ("available", "issued", "reserved")


def availability(db: Session, book_ids: list[int], library_id: int | None) -> dict[int, dict]:
    """Per book: copies in stock, copies free now, earliest due date of issued copies and queue length.

    library_id=None means 'no extra filter' (superadmin reading all branches); ids still identify one row each.
    """
    result = {b: {"copies_total": 0, "copies_available": 0, "earliest_due": None, "waiting": 0} for b in book_ids}
    if not book_ids:
        return result
    copy_filter = [BookCopy.book_id.in_(book_ids)]
    loan_filter = [BookCopy.book_id.in_(book_ids), Loan.status == "active"]
    res_filter = [Reservation.book_id.in_(book_ids), Reservation.status == "waiting"]
    if library_id is not None:
        copy_filter.append(BookCopy.library_id == library_id)
        loan_filter.append(Loan.library_id == library_id)
        res_filter.append(Reservation.library_id == library_id)
    for book_id, status, n in db.execute(select(BookCopy.book_id, BookCopy.status, func.count()).where(*copy_filter)
                                         .group_by(BookCopy.book_id, BookCopy.status)):
        if status in STOCK_STATES:
            result[book_id]["copies_total"] += n
        if status == "available":
            result[book_id]["copies_available"] += n
    for book_id, due in db.execute(select(BookCopy.book_id, func.min(Loan.due_date)).join(
            Loan, Loan.copy_id == BookCopy.id).where(*loan_filter).group_by(BookCopy.book_id)):
        result[book_id]["earliest_due"] = due
    for book_id, n in db.execute(select(Reservation.book_id, func.count()).where(*res_filter)
                                 .group_by(Reservation.book_id)):
        result[book_id]["waiting"] = n
    return result


def availability_label(info: dict) -> str:
    """Badge text for the UI: available / reserved / issued."""
    if info["copies_available"] > 0:
        return "available"
    if info["copies_total"] == 0:
        return "unavailable"
    return "issued"
