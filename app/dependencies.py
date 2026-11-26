"""
============================================================
 DAY 6 — AUTHENTICATION FUNDAMENTALS (part 2: protected routes)
============================================================
This file answers two separate questions, one function each:

  get_current_user  -> WHO are you?    (authentication)
  require_role       -> WHAT can you do? (authorization)

A "protected route" is simply a FastAPI endpoint that takes
`user: CurrentUser` (or `admin: AdminUser`) as a parameter. FastAPI runs
the dependency BEFORE the endpoint's own code, so by the time your
function body runs, you already know the request is from a real,
logged-in user (or specifically an organization admin).

oauth2_scheme is what makes the green "Authorize" button appear in
Swagger UI — it reads the "Authorization: Bearer <token>" header for us.
"""
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select

from app.core.database import DB
from app.core.security import decode_access_token
from app.models import Employee, Organization, User

# Tells FastAPI/Swagger where to log in and how to read the 'Authorization: Bearer <token>' header.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


# AUTHENTICATION: who is calling? Used by every protected endpoint through the CurrentUser shortcut.
def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: DB, request: Request) -> User:
    """Reads the Bearer token, verifies it, and loads the matching User row.
    Any failure (bad signature, expired, unknown user) -> 401 Unauthorized."""
    error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        username = decode_access_token(token).get("sub")
    except jwt.PyJWTError:
        raise error
    if not username:
        raise error
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not user.is_active:
        raise error
    # Block users whose organization was deactivated by the superadmin.
    if user.organization_id is not None:
        organization = db.get(Organization, user.organization_id)
        if organization is None or not organization.is_active:
            raise error
    # Accounts with a temporary password may only read their profile and change the password until they do.
    if user.must_change_password and request.url.path not in {
        "/auth/me",
        "/auth/change-password",
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Change your temporary password before continuing.",
        )
    return user


# Shortcut: `user: CurrentUser` in an endpoint = "must be logged in".
CurrentUser = Annotated[User, Depends(get_current_user)]


# AUTHORIZATION: builds a dependency that only lets the listed roles through (wrong role -> 403).
def require_role(*allowed_roles: str):
    """Factory that builds a role-checking dependency.
    Wrong role -> 403 Forbidden (different from 401: you ARE logged in,
    you're just not ALLOWED to do this)."""

    def checker(user: CurrentUser) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(allowed_roles)}",
            )
        # An admin must belong to an organization, otherwise their data scope would be undefined.
        if user.role == "admin" and user.organization_id is None:
            raise HTTPException(status_code=403, detail="This admin account is not linked to an organization")
        return user

    return checker


# The organization admin is the only tenant role that can manage organization data.
# Only the organization admin can change organization data (superadmin is read-only on tenant data).
ADMIN_ROLES = ("admin",)
AdminUser = Annotated[User, Depends(require_role(*ADMIN_ROLES))]

# Shortcuts for the AI-agent endpoints.
SuperAdminUser = Annotated[User, Depends(require_role("superadmin"))]
OrgAdminUser = Annotated[User, Depends(require_role("admin"))]


# For employee-only actions (check-in, leave, tracking consent): loads the Employee profile linked to the login.
def get_current_employee(user: CurrentUser, db: DB) -> Employee:
    """Loads the active Employee profile linked to the logged-in account."""
    if user.role != "employee":
        raise HTTPException(status_code=403, detail="An employee account is required")
    employee = db.scalar(select(Employee).where(Employee.user_id == user.id, Employee.is_deleted.is_(False)))
    if not employee:
        raise HTTPException(status_code=404, detail="No employee profile linked to this account")
    return employee


CurrentEmployee = Annotated[Employee, Depends(get_current_employee)]
