"""Email/password authentication, pre-approved employee registration and password changes."""
from datetime import datetime, timedelta, timezone
import hashlib
import re
import secrets
from typing import Annotated, Optional

from fastapi import APIRouter, Form, HTTPException, Request
from sqlalchemy import delete, func, or_, select

from app.core.database import DB
from app.core.security import create_access_token, hash_password, verify_password
from app.dependencies import CurrentUser
from app.models import Employee, LoginAttempt, Organization, User
from app.schemas import PasswordChange, Token, UserOut, UserRegister

router = APIRouter(prefix="/auth", tags=["Auth"])
# Brute-force protection: after LOGIN_LIMIT failed attempts within LOGIN_WINDOW the email is blocked with HTTP 429.
LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_LIMIT = 5
# A fake hash checked when the email does not exist, so a wrong email and a wrong password take the same time
# (prevents guessing which emails are registered).
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(24))


# Legacy: every account still has a username. Build one from the email and make it unique.
def _username_for(email: str, requested: Optional[str], db: DB) -> str:
    base = re.sub(r"[^a-zA-Z0-9._-]", ".", (requested or email.split("@", 1)[0])).strip(".")[:50] or "employee"
    candidate = base
    suffix = 1
    while db.scalar(select(User.id).where(User.username == candidate)):
        marker = f".{suffix}"
        candidate = f"{base[:50 - len(marker)]}{marker}"
        suffix += 1
    return candidate


# POST /auth/register - an employee creates their own login (only for an email the admin pre-added).
@router.post("/register", response_model=UserOut, status_code=201)
def register(data: UserRegister, db: DB):
    """Attach a new employee login only to an active, unlinked, pre-added employee record."""
    email = str(data.email).strip().lower()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise HTTPException(status_code=400, detail="This email is already registered.")
    # Registration is allowed ONLY for an active employee profile that an admin already added and that has no login yet.
    employee = db.scalar(select(Employee).where(
        func.lower(Employee.email) == email,
        Employee.user_id.is_(None),
        Employee.status == "active",
        Employee.is_deleted.is_(False),
    ))
    if employee is None:
        raise HTTPException(status_code=400, detail="This email is not on the active employee roster.")
    organization = db.get(Organization, employee.organization_id)
    if organization is None or not organization.is_active:
        raise HTTPException(status_code=400, detail="This email is not on the active employee roster.")

    # Role and organization come from the employee profile, never from the request, so nobody can register as admin.
    user = User(
        organization_id=employee.organization_id,
        username=_username_for(email, data.username, db),
        email=email,
        full_name=employee.full_name,
        hashed_password=hash_password(data.password),
        role="employee",
    )
    employee.user_id = user.id
    db.add(user)
    db.flush()
    employee.user_id = user.id
    db.commit()
    db.refresh(user)
    return user


# POST /auth/login - email + password in, JWT access token out. Rate-limited per email.
@router.post("/login", response_model=Token)
def login(
    request: Request,
    db: DB,
    password: Annotated[str, Form()],
    email: Annotated[Optional[str], Form()] = None,
    username: Annotated[Optional[str], Form()] = None,
):
    """Log in by email. The old username form field remains accepted for existing clients."""
    # The form field is 'email'; the old 'username' field is still accepted for existing clients.
    login_id = (email or username or "").strip()
    normalized_email = login_id.lower()
    identifier = normalized_email if "@" in normalized_email else f"legacy:{normalized_email}"
    # Failed attempts are stored under a SHA-256 hash of the email, not the email itself.
    identifier_hash = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Housekeeping: forget attempts older than a day.
    db.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at < now - timedelta(days=1)))
    recent_attempts = db.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.identifier_hash == identifier_hash,
        LoginAttempt.attempted_at >= now - LOGIN_WINDOW,
    )) or 0
    # Too many recent failures -> refuse before even checking the password.
    if recent_attempts >= LOGIN_LIMIT:
        db.commit()
        raise HTTPException(status_code=429, detail="Too many sign-in attempts. Try again later.")

    if not login_id:
        user = None
    elif "@" in normalized_email:
        user = db.scalar(select(User).where(func.lower(User.email) == normalized_email))
    else:
        user = db.scalar(select(User).where(User.username == login_id))

    # Always verify a password (real or dummy hash) so timing does not reveal whether the account exists.
    valid_password = verify_password(password, user.hashed_password if user else _DUMMY_PASSWORD_HASH)
    organization = db.get(Organization, user.organization_id) if user and user.organization_id is not None else None
    # The account must be active and, if it belongs to an organization, that organization must be active too.
    valid_account = bool(user and user.is_active and (user.organization_id is None or (organization and organization.is_active)))
    if not valid_password or not valid_account:
        db.add(LoginAttempt(identifier_hash=identifier_hash, attempted_at=now))
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    # Successful login: clear the failed-attempt counter.
    db.execute(delete(LoginAttempt).where(LoginAttempt.identifier_hash == identifier_hash))
    db.commit()
    # Issue the JWT (contains username, role and expiry).
    return Token(access_token=create_access_token(user.username, user.role), token_type="bearer")


# GET /auth/me - who am I? The frontend calls this after login to learn the role and whether a password change is required.
@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user


# POST /auth/change-password - required once for accounts created with a temporary password.
@router.post("/change-password", response_model=UserOut)
def change_password(data: PasswordChange, db: DB, user: CurrentUser):
    if not verify_password(data.current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    if verify_password(data.new_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Choose a password you have not used before.")
    user.hashed_password = hash_password(data.new_password)
    user.must_change_password = False
    db.commit()
    db.refresh(user)
    return user
