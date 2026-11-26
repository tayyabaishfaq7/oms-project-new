"""Circulation tables: Loan, Reservation and Fine, with indexes and the one-active-loan-per-copy guard."""
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from lms.core.time import now_utc
from lms.db import Base
from lms.models.catalog import Book, BookCopy
from lms.models.tenant import Member


class Loan(Base):
    """A copy lent to a member. Dates are LOCAL calendar dates (Asia/Karachi)."""

    __tablename__ = "lms_loans"
    __table_args__ = (
        CheckConstraint("status IN ('active','returned','lost')", name="ck_loans_status"),
        # A copy can have only ONE active loan: the database itself prevents a double issue.
        Index(
            "uq_loans_one_active_per_copy", "copy_id", unique=True,
            postgresql_where=text("status = 'active'"), sqlite_where=text("status = 'active'"),
        ),
        Index("ix_loans_library_status", "library_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    copy_id: Mapped[int] = mapped_column(ForeignKey("lms_book_copies.id"), index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("lms_members.id"), index=True)
    issued_by: Mapped[int | None] = mapped_column(ForeignKey("lms_users.id"))
    issue_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date, index=True)
    return_date: Mapped[date | None] = mapped_column(Date)
    renew_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    copy: Mapped[BookCopy] = relationship()
    member: Mapped[Member] = relationship()


class Reservation(Base):
    """A member's place in the queue for a book. Queue order = created_at then id (first in, first out)."""

    __tablename__ = "lms_reservations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('waiting','ready','fulfilled','cancelled','expired')", name="ck_reservations_status"
        ),
        # A member can hold only one open reservation per book.
        Index(
            "uq_reservations_open_member_book", "member_id", "book_id", unique=True,
            postgresql_where=text("status IN ('waiting','ready')"),
            sqlite_where=text("status IN ('waiting','ready')"),
        ),
        Index("ix_reservations_book_status", "book_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("lms_books.id"))
    member_id: Mapped[int] = mapped_column(ForeignKey("lms_members.id"), index=True)
    copy_id: Mapped[int | None] = mapped_column(ForeignKey("lms_book_copies.id"))  # held copy once 'ready'
    status: Mapped[str] = mapped_column(String(20), default="waiting")
    ready_until: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    book: Mapped[Book] = relationship()
    member: Mapped[Member] = relationship()


class Fine(Base):
    """A money amount (PKR) a member owes for a loan: late, lost or damaged. Computed by code only."""

    __tablename__ = "lms_fines"
    __table_args__ = (
        CheckConstraint("reason IN ('late','lost','damaged')", name="ck_fines_reason"),
        CheckConstraint("status IN ('unpaid','paid','waived')", name="ck_fines_status"),
        Index("ix_fines_member_status", "member_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    loan_id: Mapped[int] = mapped_column(ForeignKey("lms_loans.id"), index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("lms_members.id"))
    amount: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="unpaid")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    waived_by: Mapped[int | None] = mapped_column(ForeignKey("lms_users.id"))
    note: Mapped[str | None] = mapped_column(Text)

    loan: Mapped[Loan] = relationship()
    member: Mapped[Member] = relationship()
