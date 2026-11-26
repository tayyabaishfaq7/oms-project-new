"""FastAPI dependencies: turn the JWT into a trusted request context and enforce roles on every request."""
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from lms.core.security import decode_token
from lms.db import get_db
from lms.models import Library, User

_bearer = HTTPBearer(auto_error=False)


@dataclass
class Ctx:
    """Who is calling: the single source of scope (user id, role, library) for routers, services and agents."""

    user: User

    @property
    def user_id(self) -> int:
        """Id of the logged-in user."""
        return self.user.id

    @property
    def role(self) -> str:
        """superadmin, librarian or student."""
        return self.user.role

    @property
    def library_id(self) -> int | None:
        """Library of the user (None for the superadmin)."""
        return self.user.library_id


def _load_ctx(creds: HTTPAuthorizationCredentials | None, db: Session, allow_password_change: bool) -> Ctx:
    """Validate the token, reload the user from the database and build the context."""
    if creds is None:
        raise HTTPException(401, "Not authenticated")
    try:
        payload = decode_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(401, "Session expired or invalid. Please log in again.")
    user = db.get(User, int(payload["sub"]))
    # The database is the truth: a token can never grant a role or library the user no longer has.
    if (user is None or not user.is_active or user.role != payload.get("role")
            or user.library_id != payload.get("lib")):
        raise HTTPException(401, "Session expired or invalid. Please log in again.")
    if user.library_id is not None:
        library = db.get(Library, user.library_id)
        if library is None or not library.is_active:
            raise HTTPException(403, "This library is deactivated")
    if user.must_change_password and not allow_password_change:
        raise HTTPException(403, "You must change your temporary password first")
    return Ctx(user)


def current_ctx(creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: Session = Depends(get_db)) -> Ctx:
    """Context for normal endpoints (blocks users who still have a temporary password)."""
    return _load_ctx(creds, db, allow_password_change=False)


def ctx_allow_password_change(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                              db: Session = Depends(get_db)) -> Ctx:
    """Context for /auth/me and /auth/change-password (usable with a temporary password)."""
    return _load_ctx(creds, db, allow_password_change=True)


def require_roles(*roles: str, message: str = "You are not allowed to do this"):
    """Build a dependency that only lets the given roles through (403 otherwise)."""
    def dependency(ctx: Ctx = Depends(current_ctx)) -> Ctx:
        if ctx.role not in roles:
            raise HTTPException(403, message)
        return ctx
    return dependency


# Common role guards.
require_superadmin = require_roles("superadmin", message="Only the super administrator can do this")
require_staff = require_roles("superadmin", "librarian", message="Only library staff can do this")
require_librarian = require_roles("librarian", message="Only a librarian of this branch can change branch data "
                                                       "(the super administrator has read-only access)")


def pagination(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)) -> tuple[int, int]:
    """Shared page / page_size query parameters."""
    return page, page_size
