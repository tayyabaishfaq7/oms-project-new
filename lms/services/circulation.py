"""Circulation rules in code (never in the AI): issue, return, renew, mark lost, pay/waive fines.

Every public function runs in ONE database transaction (a single commit at the end, rollback on any error) and uses
a compare-and-set UPDATE on the copy/loan status so two simultaneous requests can never double-issue a copy.
"""
from datetime import date, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from lms.config import settings
from lms.core.audit import audit
from lms.core.errors import NotFound, RuleError
from lms.core.time import now_utc
from lms.models import Book, BookCopy, Fine, Loan, Member, Reservation
from lms.services.fines import late_fine, lost_fine
from lms.services.reservations import OPEN, expire_ready, promote_queue


def member_standing(db: Session, member: Member, today: date) -> dict:
    """Facts and blocking reasons for 'can this member borrow another book?' (used by the API and the AI)."""
    active = db.scalar(select(func.count()).select_from(Loan).where(Loan.member_id == member.id, Loan.status == "active")) or 0
    overdue = db.scalar(select(func.count()).select_from(Loan).where(
        Loan.member_id == member.id, Loan.status == "active", Loan.due_date < today)) or 0
    unpaid = db.scalar(select(func.coalesce(func.sum(Fine.amount), 0)).where(
        Fine.member_id == member.id, Fine.status == "unpaid")) or 0
    reasons = []
    if member.status != "active":
        reasons.append(f"Membership is {member.status}")
    if active >= member.max_books:
        reasons.append(f"Borrowing limit reached ({active} of {member.max_books} books)")
    if overdue:
        reasons.append(f"Member has {overdue} overdue book(s)")
    if unpaid > settings.fine_block_limit:
        reasons.append(f"Unpaid fines PKR {unpaid} are above the PKR {settings.fine_block_limit} limit")
    return {"status": member.status, "active_loans": active, "max_books": member.max_books, "overdue_loans": overdue,
            "unpaid_fines": int(unpaid), "fine_block_limit": settings.fine_block_limit, "can_borrow": not reasons,
            "reasons": reasons}


def _member(db: Session, library_id: int, member_id: int) -> Member:
    """Member of the library (soft-deleted ones count as missing)."""
    m = db.scalar(select(Member).where(Member.id == member_id, Member.library_id == library_id,
                                       Member.is_deleted.is_(False)))
    if m is None:
        raise NotFound("Member")
    return m


def _copy_by_barcode(db: Session, library_id: int, barcode: str) -> BookCopy:
    """Copy of the library by barcode."""
    copy = db.scalar(select(BookCopy).where(BookCopy.library_id == library_id, BookCopy.barcode == barcode.strip()))
    if copy is None:
        raise NotFound("Copy")
    return copy


def issue_loan(db: Session, *, library_id: int, member_id: int, barcode: str, issued_by: int,
               today: date) -> Loan:
    """Lend a copy to a member after checking every rule; atomic and safe against double issue."""
    try:
        expire_ready(db, library_id, today)
        copy = _copy_by_barcode(db, library_id, barcode)
        member = _member(db, library_id, member_id)
        book = db.get(Book, copy.book_id)
        if book.is_deleted:
            raise RuleError("This book has been withdrawn from the catalogue")
        standing = member_standing(db, member, today)
        if standing["reasons"]:
            raise RuleError(standing["reasons"][0])
        if db.scalar(select(Loan.id).join(BookCopy, BookCopy.id == Loan.copy_id).where(
                Loan.member_id == member.id, Loan.status == "active", BookCopy.book_id == book.id)):
            raise RuleError("Member already has a copy of this book")
        held = db.scalar(select(Reservation).where(Reservation.member_id == member.id, Reservation.book_id == book.id,
                                                   Reservation.status == "ready"))
        if held is not None and held.copy_id != copy.id:
            held_copy = db.get(BookCopy, held.copy_id)
            raise RuleError(f"A copy is being held for this member: issue barcode {held_copy.barcode}")
        if copy.status == "reserved":
            if held is None or held.copy_id != copy.id:
                raise RuleError("This copy is being held for another member")
            expected = "reserved"
        elif copy.status == "available":
            expected = "available"
        else:
            raise RuleError(f"This copy cannot be issued (status: {copy.status})")
        # Compare-and-set: only one concurrent request can flip the copy to 'issued'.
        flipped = db.execute(update(BookCopy).where(BookCopy.id == copy.id, BookCopy.status == expected)
                             .values(status="issued")).rowcount
        if flipped != 1:
            raise RuleError("This copy was just issued to someone else")
        loan = Loan(library_id=library_id, copy_id=copy.id, member_id=member.id, issued_by=issued_by,
                    issue_date=today, due_date=today + timedelta(days=settings.loan_days), status="active")
        db.add(loan)
        db.flush()
        db.execute(update(Reservation).where(Reservation.member_id == member.id, Reservation.book_id == book.id,
                                             Reservation.status.in_(OPEN)).values(status="fulfilled"))
        audit(db, library_id=library_id, user_id=issued_by, action="loan.issue", entity="loan", entity_id=loan.id,
              detail={"barcode": copy.barcode, "member_id": member.id, "due": loan.due_date.isoformat()})
        db.commit()
        return loan
    except IntegrityError as exc:  # the partial unique index caught a simultaneous double issue
        db.rollback()
        raise RuleError("This copy is already issued") from exc
    except Exception:
        db.rollback()
        raise


def return_loan(db: Session, *, library_id: int, barcode: str, user_id: int, today: date, damaged: bool = False,
                damage_amount: int | None = None) -> dict:
    """Take a copy back: late fine (same transaction), optional damage fine, then serve the reservation queue."""
    try:
        copy = _copy_by_barcode(db, library_id, barcode)
        loan = db.scalar(select(Loan).where(Loan.copy_id == copy.id, Loan.status == "active"))
        if loan is None:
            raise RuleError("This copy is not on loan")
        if damaged and (damage_amount is None or damage_amount <= 0):
            raise RuleError("Enter the damage amount in PKR (greater than zero)", 422)
        book = db.get(Book, copy.book_id)
        closed = db.execute(update(Loan).where(Loan.id == loan.id, Loan.status == "active")
                            .values(status="returned", return_date=today)).rowcount
        if closed != 1:
            raise RuleError("This loan was just closed by someone else")
        db.refresh(loan)
        fines: list[Fine] = []
        late = late_fine(loan.due_date, today, book.price)
        if late > 0:
            fines.append(Fine(library_id=library_id, loan_id=loan.id, member_id=loan.member_id, amount=late, reason="late"))
        if damaged:
            fines.append(Fine(library_id=library_id, loan_id=loan.id, member_id=loan.member_id, amount=damage_amount,
                              reason="damaged"))
        db.add_all(fines)
        copy.status = "damaged" if damaged else "available"
        db.flush()
        ready = promote_queue(db, copy, today) if copy.status == "available" else None
        audit(db, library_id=library_id, user_id=user_id, action="loan.return", entity="loan", entity_id=loan.id,
              detail={"barcode": copy.barcode, "fines": [(f.reason, f.amount) for f in fines], "damaged": damaged})
        db.commit()
        return {"loan": loan, "fines": fines, "ready_reservation": ready}
    except Exception:
        db.rollback()
        raise


def mark_lost(db: Session, *, library_id: int, loan_id: int, user_id: int) -> dict:
    """Declare a lent copy lost: loan 'lost', copy 'lost', fine = book price + lost fee."""
    try:
        loan = db.scalar(select(Loan).where(Loan.id == loan_id, Loan.library_id == library_id))
        if loan is None:
            raise NotFound("Loan")
        closed = db.execute(update(Loan).where(Loan.id == loan.id, Loan.status == "active").values(status="lost")).rowcount
        if closed != 1:
            raise RuleError("Only a loan that is still active can be marked lost")
        db.refresh(loan)
        copy = db.get(BookCopy, loan.copy_id)
        copy.status = "lost"
        fine = Fine(library_id=library_id, loan_id=loan.id, member_id=loan.member_id,
                    amount=lost_fine(db.get(Book, copy.book_id).price), reason="lost")
        db.add(fine)
        db.flush()
        audit(db, library_id=library_id, user_id=user_id, action="loan.lost", entity="loan", entity_id=loan.id,
              detail={"fine": fine.amount})
        db.commit()
        return {"loan": loan, "fine": fine}
    except Exception:
        db.rollback()
        raise


def renew_loan(db: Session, *, library_id: int, loan_id: int, user_id: int, today: date,
               only_member_id: int | None = None) -> Loan:
    """Extend a loan by 7 days (max 2 times) unless it is overdue or someone is waiting for the book.

    only_member_id is set for students so they can renew only their own loans (others look like 'not found').
    """
    try:
        stmt = select(Loan).where(Loan.id == loan_id, Loan.library_id == library_id)
        if only_member_id is not None:
            stmt = stmt.where(Loan.member_id == only_member_id)
        loan = db.scalar(stmt)
        if loan is None:
            raise NotFound("Loan")
        if loan.status != "active":
            raise RuleError("Only an active loan can be renewed")
        member = db.get(Member, loan.member_id)
        if member.status != "active":
            raise RuleError(f"Membership is {member.status}; renewal is not possible")
        if loan.due_date < today:
            raise RuleError("This loan is overdue and cannot be renewed. Return the book and pay the fine.")
        if loan.renew_count >= settings.max_renewals:
            raise RuleError(f"This loan has already been renewed {settings.max_renewals} times (the maximum)")
        book_id = db.scalar(select(BookCopy.book_id).where(BookCopy.id == loan.copy_id))
        queue = db.scalar(select(func.count()).select_from(Reservation).where(
            Reservation.library_id == library_id, Reservation.book_id == book_id, Reservation.status.in_(OPEN),
            Reservation.member_id != loan.member_id)) or 0
        if queue:
            raise RuleError("Another member has reserved this book, so it cannot be renewed")
        # Compare-and-set on renew_count prevents two simultaneous renewals from both succeeding.
        done = db.execute(update(Loan).where(Loan.id == loan.id, Loan.renew_count == loan.renew_count)
                          .values(renew_count=loan.renew_count + 1,
                                  due_date=loan.due_date + timedelta(days=settings.renew_days))).rowcount
        if done != 1:
            raise RuleError("This loan was just changed. Please try again.")
        db.refresh(loan)
        audit(db, library_id=library_id, user_id=user_id, action="loan.renew", entity="loan", entity_id=loan.id,
              detail={"new_due": loan.due_date.isoformat(), "renew_count": loan.renew_count})
        db.commit()
        return loan
    except Exception:
        db.rollback()
        raise


def pay_fine(db: Session, *, library_id: int, fine_id: int, user_id: int) -> Fine:
    """Record that a fine was paid at the desk."""
    try:
        fine = db.scalar(select(Fine).where(Fine.id == fine_id, Fine.library_id == library_id))
        if fine is None:
            raise NotFound("Fine")
        done = db.execute(update(Fine).where(Fine.id == fine.id, Fine.status == "unpaid")
                          .values(status="paid", paid_at=now_utc())).rowcount
        if done != 1:
            raise RuleError(f"This fine is already {fine.status}")
        db.refresh(fine)
        audit(db, library_id=library_id, user_id=user_id, action="fine.pay", entity="fine", entity_id=fine.id,
              detail={"amount": fine.amount})
        db.commit()
        return fine
    except Exception:
        db.rollback()
        raise


def waive_fine(db: Session, *, library_id: int, fine_id: int, user_id: int, note: str) -> Fine:
    """Waive an unpaid fine; a note explaining why is required."""
    if not note.strip():
        raise RuleError("A note is required to waive a fine", 422)
    try:
        fine = db.scalar(select(Fine).where(Fine.id == fine_id, Fine.library_id == library_id))
        if fine is None:
            raise NotFound("Fine")
        done = db.execute(update(Fine).where(Fine.id == fine.id, Fine.status == "unpaid")
                          .values(status="waived", waived_by=user_id, note=note.strip())).rowcount
        if done != 1:
            raise RuleError(f"This fine is already {fine.status}")
        db.refresh(fine)
        audit(db, library_id=library_id, user_id=user_id, action="fine.waive", entity="fine", entity_id=fine.id,
              detail={"amount": fine.amount, "note": note.strip()})
        db.commit()
        return fine
    except Exception:
        db.rollback()
        raise
