"""Pydantic schemas for login, token and password change."""
from pydantic import BaseModel, ConfigDict, Field


class LoginIn(BaseModel):
    """Login request body."""

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    """A user as shown to the client (never includes the password hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: str
    library_id: int | None
    is_active: bool
    must_change_password: bool


class TokenOut(BaseModel):
    """Login response: bearer token plus the user."""

    access_token: str
    token_type: str = "bearer"
    user: UserOut


class ChangePasswordIn(BaseModel):
    """Password change request."""

    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)
