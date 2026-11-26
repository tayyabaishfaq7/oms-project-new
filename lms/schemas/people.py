"""Pydantic schemas for libraries, users and members."""
from pydantic import BaseModel, ConfigDict, Field


class LibraryCreate(BaseModel):
    """Create a branch together with its first librarian (superadmin only)."""

    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=10, pattern=r"^[A-Za-z0-9]+$")
    address: str | None = Field(default=None, max_length=255)
    librarian_name: str = Field(min_length=2, max_length=120)
    librarian_email: str = Field(min_length=5, max_length=255)


class LibraryOut(BaseModel):
    """A branch as shown to the client."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    address: str | None
    is_active: bool


class MemberIn(BaseModel):
    """Create a member; with login_email a student login with a temporary password is created too."""

    roll_no: str = Field(min_length=1, max_length=30)
    full_name: str = Field(min_length=2, max_length=120)
    department: str = Field(min_length=1, max_length=80)
    semester: int = Field(default=1, ge=1, le=12)
    phone: str | None = Field(default=None, max_length=30)
    max_books: int | None = Field(default=None, ge=1, le=10)
    login_email: str | None = Field(default=None, max_length=255)


class MemberUpdate(BaseModel):
    """Partial update of a member (only the fields sent are changed)."""

    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    department: str | None = Field(default=None, min_length=1, max_length=80)
    semester: int | None = Field(default=None, ge=1, le=12)
    phone: str | None = Field(default=None, max_length=30)
    status: str | None = Field(default=None, pattern=r"^(active|suspended|graduated)$")
    max_books: int | None = Field(default=None, ge=1, le=10)
