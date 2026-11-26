"""Reservation queue (first in, first out): create, cancel, promote the next waiting member, expire stale holds."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lms.config import settings
from lms.core.audit import audit
from lms.core.errors import NotFound, RuleError
from lms.models import Book, BookCopy, Loan, Member, Reservation
from lms.services.catalog import STOCK_STATES

OPEN = ("waiting", "ready")


def queue_position(db: Session, res: Reservation) -> int | None:
    """1-based place of an open reservation in its book's queue (None when closed)."""
    if res.status not in OPEN:
        return None
    ahead = db.scalar(select(func.count()).select_from(Reservation).where(
        Reservation.library_id == res.library_id, Reservation.book_id == res.book_id, Reservation.status.in_(OPEN),
        (Reservation.created_at < res.created_at) | ((Reservation.created_at == res.created_at) & (Reservation.id < res.id))))
    return (ahead or 0) + 1


def promote_queue(db: Session, copy: BookCopy, today: date) -> Reservation | None:
    """A copy just became free: hold it for the first waiting member (active, not deleted) for the hold period.

    The copy must already have status 'available'. Returns the reservation that became 'ready', if any.
    """
    waiting = db.scalars(select(Reservation).where(
        Reservation.library_id == copy.library_id, Reservation.book_id == copy.book_id, Reservation.status == "waiting")
        .order_by(Reservation.created_at, Reservation.id)).all()
    for res in waiting:
        member = db.get(Member, res.member_id)
        if member is None or member.is_deleted or member.status != "active":
            continue  # this member cannot borrow now; the next in line gets the copy
        res.status = "ready"
        res.copy_id = copy.id
        res.ready_until = today + timedelta(days=settings.reservation_hold_days)
        copy.status = "reserved"
        return res
    return None


def expire_ready(db: Session, library_id: int, today: date) -> int:
    """Expire holds whose ready_until has passed, free their copies and move the queue on. Returns how many expired."""
    stale = db.scalars(select(Reservation).where(Reservation.library_id == library_id, Reservation.status == "ready",
                                                 Reservation.ready_until < today).order_by(Reservation.id)).all()
    for res in stale:
        res.status = "expired"
        audit(db, library_id=library_id, user_id=None, action="reservation.expire", entity="reservation", entity_id=res.id)
        copy = db.get(BookCopy, res.copy_id) if res.copy_id else None
        if copy is not None and copy.status == "reserved":
            copy.status = "available"
            db.flush()
            promote_queue(db, copy, today)
    if stale:
        db.flush()
    return len(stale)


def create_reservation(db: Session, *, library_id: int, book_id: int, member_id: int, actor_id: int,
                       today: date) -> Reservation:
    """Join the queue for a book whose copies are all out. Commits."""
    expire_ready(db, library_id, today)
    book = db.scalar(select(Book).where(Book.id == book_id, Book.library_id == library_id, Book.is_deleted.is_(False)))
    member = db.scalar(select(Member).where(Member.id == member_id, Member.library_id == library_id,
                                            Member.is_deleted.is_(False)))
    if book is None:
        raise NotFound("Book")
    if member is None:
        raise NotFound("Member")
    if member.status != "active":
        raise RuleError(f"Membership is {member.status}; reservations are not possible")
    copies = db.scalars(select(BookCopy).where(BookCopy.book_id == book.id, BookCopy.status.in_(STOCK_STATES))).all()
    if not copies:
        raise RuleError("This book has no copies in stock, so it cannot be reserved")
    if any(c.status == "available" for c in copies):
        raise RuleError("A copy is available now. Borrow it at the desk instead of reserving.")
    if db.scalar(select(Loan.id).join(BookCopy, BookCopy.id == Loan.copy_id).where(
            Loan.member_id == member.id, Loan.status == "active", BookCopy.book_id == book.id)):
        raise RuleError("You already have a copy of this book on loan")
    if db.scalar(select(Reservation.id).where(Reservation.member_id == member.id, Reservation.book_id == book.id,
                                              Reservation.status.in_(OPEN))):
        raise RuleError("You are already in the queue for this book")
    res = Reservation(library_id=library_id, book_id=book.id, member_id=member.id, status="waiting")
    db.add(res)
    db.flush()
    audit(db, library_id=library_id, user_id=actor_id, action="reservation.create", entity="reservation",
          entity_id=res.id, detail={"book_id": book.id, "member_id": member.id})
    db.commit()
    return res


def cancel_reservation(db: Session, *, res: Reservation, actor_id: int, today: date) -> None:
    """Cancel an open reservation; a held copy is released to the next waiting member. Commits."""
    if res.status not in OPEN:
        raise RuleError("This reservation is already closed")
    was_ready, copy_id = res.status == "ready", res.copy_id
    res.status = "cancelled"
    audit(db, library_id=res.library_id, user_id=actor_id, action="reservation.cancel", entity="reservation",
          entity_id=res.id)
    if was_ready and copy_id:
        copy = db.get(BookCopy, copy_id)
        if copy is not None and copy.status == "reserved":
            copy.status = "available"
            db.flush()
            promote_queue(db, copy, today)
    db.commit()

