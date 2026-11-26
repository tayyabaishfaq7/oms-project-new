"""Tenant and people tables: Library (branch), User (login account) and Member (borrower profile)."""
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from lms.core.time import now_utc
from lms.db import Base


class Library(Base):
    """A library branch; every business row points to one (the tenant)."""

    __tablename__ = "lms_libraries"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)  # short code used in barcodes, e.g. CEN
    address: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class User(Base):
    """A login account. superadmin has no library; librarian and student belong to exactly one."""

    __tablename__ = "lms_users"
    __table_args__ = (CheckConstraint("role IN ('superadmin','librarian','student')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int | None] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    library: Mapped[Library | None] = relationship()


class Member(Base):
    """A borrower profile (student). Soft-deleted via is_deleted; may be linked to a login User."""

    __tablename__ = "lms_members"
    __table_args__ = (
        UniqueConstraint("library_id", "roll_no", name="uq_members_library_roll"),
        CheckConstraint("status IN ('active','suspended','graduated')", name="ck_members_status"),
        Index("ix_members_library_status", "library_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("lms_users.id"), unique=True)
    roll_no: Mapped[str] = mapped_column(String(30))
    full_name: Mapped[str] = mapped_column(String(120))
    department: Mapped[str] = mapped_column(String(80))
    semester: Mapped[int] = mapped_column(Integer, default=1)
    phone: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="active")
    max_books: Mapped[int] = mapped_column(Integer, default=3)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    user: Mapped[User | None] = relationship()
