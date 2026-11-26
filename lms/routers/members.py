"""Members (student borrower profiles): list/search, create (optionally with login), update, soft-delete, /me."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from lms.config import settings
from lms.core.audit import audit
from lms.core.deps import Ctx, current_ctx, pagination, require_librarian, require_staff
from lms.core.errors import NotFound, RuleError, commit_or_conflict, flush_or_conflict
from lms.core.scope import as_dict, fetch, page_of, scoped
from lms.core.security import generate_temp_password, hash_password
from lms.db import get_db
from lms.models import Fine, Loan, Member, User
from lms.schemas.people import MemberIn, MemberUpdate

router = APIRouter(prefix="/api/members", tags=["members"])


def member_out(db: Session, members: list[Member]) -> list[dict]:
    """Serialise members with their live counters (active loans, unpaid fines in PKR) using two grouped queries."""
    ids = [m.id for m in members]
    loans = as_dict(db.execute(select(Loan.member_id, func.count()).where(Loan.member_id.in_(ids), Loan.status == "active")
                              .group_by(Loan.member_id))) if ids else {}
    fines = as_dict(db.execute(select(Fine.member_id, func.sum(Fine.amount)).where(
        Fine.member_id.in_(ids), Fine.status == "unpaid").group_by(Fine.member_id))) if ids else {}
    return [{"id": m.id, "library_id": m.library_id, "roll_no": m.roll_no, "full_name": m.full_name,
             "department": m.department, "semester": m.semester, "phone": m.phone, "status": m.status,
             "max_books": m.max_books, "user_id": m.user_id, "active_loans": loans.get(m.id, 0),
             "unpaid_fines": int(fines.get(m.id, 0) or 0)} for m in members]


# GET /api/members - librarian (own branch) or superadmin (read-only, optional library_id) - search by name/roll.
@router.get("")
def list_members(q: str | None = None, status: str | None = Query(None, pattern="^(active|suspended|graduated)$"),
                 library_id: int | None = None, paging: tuple[int, int] = Depends(pagination),
                 ctx: Ctx = Depends(require_staff), db: Session = Depends(get_db)) -> dict:
    """Members in scope (soft-deleted ones are hidden)."""
    stmt = scoped(select(Member).where(Member.is_deleted.is_(False)), Member, ctx, library_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Member.full_name.ilike(like), Member.roll_no.ilike(like)))
    if status:
        stmt = stmt.where(Member.status == status)
    rows, total = page_of(db, stmt.order_by(Member.full_name), *paging)
    return {"items": member_out(db, [r[0] for r in rows]), "total": total, "page": paging[0], "page_size": paging[1]}


# GET /api/members/me - student - the caller's own member profile.
@router.get("/me")
def my_member(ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Own profile (students only; staff have no member profile)."""
    member = db.scalar(select(Member).where(Member.user_id == ctx.user_id, Member.is_deleted.is_(False)))
    if ctx.role != "student" or member is None:
        raise NotFound("Member profile")
    return member_out(db, [member])[0]


# GET /api/members/{id} - librarian (own branch) or superadmin (read-only) - one member.
@router.get("/{member_id}")
def get_member(member_id: int, library_id: int | None = None, ctx: Ctx = Depends(require_staff),
               db: Session = Depends(get_db)) -> dict:
    """One member with counters."""
    return member_out(db, [fetch(db, Member, member_id, ctx, library_id, "Member")])[0]


# POST /api/members - librarian - creates a member; with login_email also a student login (temporary password shown once).
@router.post("", status_code=201)
def create_member(body: MemberIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Create the member (and optional login) inside the librarian's branch."""
    temp = None
    user_id = None
    if body.login_email:
        temp = generate_temp_password()
        user = User(library_id=ctx.library_id, email=body.login_email.strip().lower(), password_hash=hash_password(temp),
                    full_name=body.full_name.strip(), role="student", must_change_password=True)
        db.add(user)
        flush_or_conflict(db, "This login e-mail already exists")
        user_id = user.id
    member = Member(library_id=ctx.library_id, user_id=user_id, roll_no=body.roll_no.strip(),
                    full_name=body.full_name.strip(), department=body.department, semester=body.semester,
                    phone=body.phone, max_books=body.max_books or settings.max_active_loans)
    db.add(member)
    flush_or_conflict(db, "This roll number already exists in this library")
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="member.create", entity="member",
          entity_id=member.id, detail={"roll_no": member.roll_no})
    commit_or_conflict(db, "This roll number or login e-mail already exists")
    out = member_out(db, [member])[0]
    if temp:
        out["login_email"] = body.login_email.strip().lower()
        out["temp_password"] = temp
    return out


# PATCH /api/members/{id} - librarian - updates profile fields, status (active/suspended/graduated) or max_books.
@router.patch("/{member_id}")
def update_member(member_id: int, body: MemberUpdate, ctx: Ctx = Depends(require_librarian),
                  db: Session = Depends(get_db)) -> dict:
    """Apply only the fields that were sent."""
    member = fetch(db, Member, member_id, ctx, what="Member")
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(member, key, value)
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="member.update", entity="member",
          entity_id=member.id, detail=changes)
    db.commit()
    return member_out(db, [member])[0]


# DELETE /api/members/{id} - librarian - soft-deletes a member (refused while books are on loan); login is deactivated.
@router.delete("/{member_id}")
def delete_member(member_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Soft delete: history stays, the member disappears from lists and cannot log in."""
    member = fetch(db, Member, member_id, ctx, what="Member")
    if db.scalar(select(func.count()).select_from(Loan).where(Loan.member_id == member.id, Loan.status == "active")):
        raise RuleError("This member still has books on loan. Return them first.")
    member.is_deleted = True
    if member.user_id:
        db.get(User, member.user_id).is_active = False
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="member.deactivate", entity="member",
          entity_id=member.id)
    db.commit()
    return {"deleted": True}
