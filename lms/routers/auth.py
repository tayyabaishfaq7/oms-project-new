"""Authentication: login (rate limited), current user, password change."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.config import settings
from lms.core.audit import audit
from lms.core.deps import Ctx, ctx_allow_password_change
from lms.core.rate_limit import is_locked, record_attempt
from lms.core.security import create_token, hash_password, verify_password
from lms.db import get_db
from lms.models import User
from lms.schemas.auth import ChangePasswordIn, LoginIn, TokenOut, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])

# A real bcrypt hash checked when the e-mail is unknown, so unknown and wrong-password logins take similar time.
_DUMMY_HASH = hash_password("not-a-real-password")


def validate_new_password(password: str, current: str | None = None) -> None:
    """Enforce the password policy (minimum length, must differ from the current one)."""
    if len(password) < settings.min_password_length:
        raise HTTPException(422, f"Password must be at least {settings.min_password_length} characters long")
    if current is not None and password == current:
        raise HTTPException(422, "The new password must be different from the current one")


# POST /api/auth/login - anyone - email + password -> JWT. 5 failures in 15 minutes lock the e-mail; errors are generic.
@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)) -> TokenOut:
    """Check credentials, record the attempt and return a token."""
    email = body.email.strip().lower()
    if is_locked(db, email):
        raise HTTPException(429, f"Too many failed attempts. Please try again in {settings.login_window_minutes} minutes.")
    user = db.scalar(select(User).where(User.email == email))
    password_ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    ok = bool(user and user.is_active and password_ok)
    record_attempt(db, email, ok)
    db.commit()  # keep the attempt even though we may raise below
    if not ok or user is None:
        raise HTTPException(401, "Invalid email or password")
    return TokenOut(access_token=create_token(user.id, user.role, user.library_id), user=UserOut.model_validate(user))


# GET /api/auth/me - any logged-in user (even with a temporary password) - returns the current user.
@router.get("/me", response_model=UserOut)
def me(ctx: Ctx = Depends(ctx_allow_password_change)) -> User:
    """Return the logged-in user."""
    return ctx.user


# POST /api/auth/change-password - any logged-in user - changes the password and clears must_change_password.
@router.post("/change-password", response_model=UserOut)
def change_password(body: ChangePasswordIn, ctx: Ctx = Depends(ctx_allow_password_change),
                    db: Session = Depends(get_db)) -> User:
    """Verify the current password, apply the policy and store the new hash."""
    user = db.get(User, ctx.user_id)
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    validate_new_password(body.new_password, body.current_password)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    audit(db, library_id=user.library_id, user_id=user.id, action="auth.change_password", entity="user",
          entity_id=user.id)
    db.commit()
    return user
