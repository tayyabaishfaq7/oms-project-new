"""Catalog tables: Category, Author, Book, BookAuthor (many-to-many) and BookCopy (physical items)."""
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from lms.core.time import now_utc
from lms.db import Base


class Category(Base):
    """A subject category (e.g. Computer Science) owned by one library."""

    __tablename__ = "lms_categories"
    __table_args__ = (UniqueConstraint("library_id", "name", name="uq_categories_library_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))


class Author(Base):
    """A book author, scoped to one library."""

    __tablename__ = "lms_authors"

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))


class BookAuthor(Base):
    """Link between a book and one of its authors (library_id kept for tenant safety)."""

    __tablename__ = "lms_book_authors"

    book_id: Mapped[int] = mapped_column(ForeignKey("lms_books.id"), primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("lms_authors.id"), primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)


class Book(Base):
    """A bibliographic record (title level). Soft-deleted via is_deleted."""

    __tablename__ = "lms_books"
    __table_args__ = (
        UniqueConstraint("library_id", "isbn", name="uq_books_library_isbn"),
        Index("ix_books_library_title", "library_id", "title"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    isbn: Mapped[str] = mapped_column(String(20))
    publisher: Mapped[str | None] = mapped_column(String(120))
    year: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str] = mapped_column(String(10), default="en")
    category_id: Mapped[int | None] = mapped_column(ForeignKey("lms_categories.id"), index=True)
    price: Mapped[int] = mapped_column(Integer, default=0)  # PKR; caps late fines and sets the lost-book fine
    description: Mapped[str | None] = mapped_column(Text)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    category: Mapped[Category | None] = relationship()
    authors: Mapped[list[Author]] = relationship(secondary="lms_book_authors", order_by="Author.name")
    copies: Mapped[list["BookCopy"]] = relationship(back_populates="book")


class BookCopy(Base):
    """One physical copy of a book, identified by a barcode that is unique inside its library."""

    __tablename__ = "lms_book_copies"
    __table_args__ = (
        UniqueConstraint("library_id", "barcode", name="uq_copies_library_barcode"),
        CheckConstraint(
            "status IN ('available','issued','reserved','lost','damaged','withdrawn')", name="ck_copies_status"
        ),
        Index("ix_copies_book_status", "book_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int] = mapped_column(ForeignKey("lms_libraries.id"), index=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("lms_books.id"))
    barcode: Mapped[str] = mapped_column(String(40))
    shelf: Mapped[str | None] = mapped_column(String(20))
    condition: Mapped[str] = mapped_column(String(20), default="good")
    status: Mapped[str] = mapped_column(String(20), default="available")

    book: Mapped[Book] = relationship(back_populates="copies")
