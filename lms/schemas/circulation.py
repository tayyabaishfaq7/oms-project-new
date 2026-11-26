"""Pydantic schemas for issuing, returning, reserving and fines."""
from pydantic import BaseModel, Field


class IssueIn(BaseModel):
    """Issue a copy (by barcode) to a member."""

    member_id: int
    barcode: str = Field(min_length=1, max_length=40)


class ReturnIn(BaseModel):
    """Return a copy by barcode; damaged=true needs the damage amount in PKR."""

    barcode: str = Field(min_length=1, max_length=40)
    damaged: bool = False
    damage_amount: int | None = Field(default=None, ge=1, le=1_000_000)


class ReserveIn(BaseModel):
    """Reserve a book; students omit member_id (their own profile is used), librarians must send it."""

    book_id: int
    member_id: int | None = None


class WaiveIn(BaseModel):
    """Waive a fine with a reason."""

    note: str = Field(min_length=3, max_length=500)
