"""Pydantic schemas for categories, authors, books and copies."""
from pydantic import BaseModel, Field


class CategoryIn(BaseModel):
    """Create or rename a category."""

    name: str = Field(min_length=2, max_length=80)


class AuthorIn(BaseModel):
    """Create or rename an author."""

    name: str = Field(min_length=2, max_length=120)


class BookIn(BaseModel):
    """Create a book (author_ids must belong to the same library)."""

    title: str = Field(min_length=1, max_length=255)
    isbn: str = Field(min_length=5, max_length=20)
    publisher: str | None = Field(default=None, max_length=120)
    year: int | None = Field(default=None, ge=1000, le=2100)
    language: str = Field(default="en", max_length=10)
    category_id: int | None = None
    price: int = Field(default=0, ge=0, le=1_000_000)
    description: str | None = Field(default=None, max_length=5000)
    author_ids: list[int] = Field(default_factory=list, max_length=10)


class BookUpdate(BaseModel):
    """Partial update of a book."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    isbn: str | None = Field(default=None, min_length=5, max_length=20)
    publisher: str | None = Field(default=None, max_length=120)
    year: int | None = Field(default=None, ge=1000, le=2100)
    language: str | None = Field(default=None, max_length=10)
    category_id: int | None = None
    price: int | None = Field(default=None, ge=0, le=1_000_000)
    description: str | None = Field(default=None, max_length=5000)
    author_ids: list[int] | None = Field(default=None, max_length=10)


class CopyIn(BaseModel):
    """Add a physical copy of a book."""

    book_id: int
    barcode: str = Field(min_length=3, max_length=40)
    shelf: str | None = Field(default=None, max_length=20)
    condition: str = Field(default="good", pattern=r"^(good|fair|poor)$")


class CopyUpdate(BaseModel):
    """Update a copy. Status can only be set to available, damaged, lost or withdrawn (never issued/reserved by hand)."""

    shelf: str | None = Field(default=None, max_length=20)
    condition: str | None = Field(default=None, pattern=r"^(good|fair|poor)$")
    status: str | None = Field(default=None, pattern=r"^(available|damaged|lost|withdrawn)$")
