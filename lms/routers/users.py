"""User accounts: list, deactivate/activate and reset passwords (librarian: own branch students; superadmin: librarians)."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.core.audit import audit
from lms.core.deps import Ctx, pagination, require_staff
from lms.core.errors import NotFound, RuleError
from lms.core.scope import page_of, scoped
from lms.core.security import generate_temp_password, hash_password
from lms.db import get_db
from lms.models import User
from lms.schemas.auth import UserOut

router = APIRouter(prefix="/api/users", tags=["users"])


def _manageable(db: Session, ctx: Ctx, user_id: int) -> User:
    """Load a user the caller may manage: a librarian manages students of their branch; the superadmin manages
    librarians and students. Anything else behaves like 'not found'."""
    user = db.scalar(scoped(select(User).where(User.id == user_id), User, ctx))
    if user is None or user.role == "superadmin":
        raise NotFound("User")
    if ctx.role == "librarian" and user.role != "student":
        raise NotFound("User")
    return user


# GET /api/users - librarian (own branch) or superadmin (all, optional library_id) - paginated user list.
@router.get("")
def list_users(role: str | None = Query(None, pattern="^(librarian|student)$"), library_id: int | None = None,
               paging: tuple[int, int] = Depends(pagination), ctx: Ctx = Depends(require_staff),
               db: Session = Depends(get_db)) -> dict:
    """Users in scope, newest first."""
    stmt = scoped(select(User).where(User.role != "superadmin"), User, ctx, library_id)
    if ctx.role == "librarian":
        stmt = stmt.where(User.role == "student")
    if role:
        stmt = stmt.where(User.role == role)
    rows, total = page_of(db, stmt.order_by(User.id.desc()), *paging)
    return {"items": [UserOut.model_validate(r[0]) for r in rows], "total": total, "page": paging[0],
            "page_size": paging[1]}


# POST /api/users/{id}/reset-password - librarian (students) or superadmin - sets a new temporary password (shown once).
@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, ctx: Ctx = Depends(require_staff), db: Session = Depends(get_db)) -> dict:
    """Generate a temporary password and force a change at next login."""
    user = _manageable(db, ctx, user_id)
    temp = generate_temp_password()
    user.password_hash = hash_password(temp)
    user.must_change_password = True
    audit(db, library_id=user.library_id, user_id=ctx.user_id, action="user.reset_password", entity="user",
          entity_id=user.id)
    db.commit()
    return {"email": user.email, "temp_password": temp}


# POST /api/users/{id}/deactivate - librarian (students) or superadmin - blocks login without deleting history.
@router.post("/{user_id}/deactivate", response_model=UserOut)
def deactivate(user_id: int, ctx: Ctx = Depends(require_staff), db: Session = Depends(get_db)) -> User:
    """Deactivate a user (not yourself)."""
    user = _manageable(db, ctx, user_id)
    if user.id == ctx.user_id:
        raise RuleError("You cannot deactivate your own account")
    user.is_active = False
    audit(db, library_id=user.library_id, user_id=ctx.user_id, action="user.deactivate", entity="user",
          entity_id=user.id)
    db.commit()
    return user


# POST /api/users/{id}/activate - librarian (students) or superadmin - re-enables a deactivated user.
@router.post("/{user_id}/activate", response_model=UserOut)
def activate(user_id: int, ctx: Ctx = Depends(require_staff), db: Session = Depends(get_db)) -> User:
    """Re-enable a user."""
    user = _manageable(db, ctx, user_id)
    user.is_active = True
    audit(db, library_id=user.library_id, user_id=ctx.user_id, action="user.activate", entity="user",
          entity_id=user.id)
    db.commit()
    return user
