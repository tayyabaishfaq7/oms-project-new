"""Fines: students see only their own; librarians list, record payments and waive; amounts come from code only."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lms.core.deps import Ctx, current_ctx, pagination, require_librarian
from lms.core.scope import page_of, scoped, student_member
from lms.db import get_db
from lms.models import Book, BookCopy, Fine, Loan, Member
from lms.schemas.circulation import WaiveIn
from lms.services import circulation

router = APIRouter(prefix="/api/fines", tags=["fines"])


def fine_rows(db: Session, fines: list[Fine]) -> list[dict]:
    """Serialise fines with member name and book title."""
    out = []
    for f in fines:
        member = db.get(Member, f.member_id)
        title = db.scalar(select(Book.title).join(BookCopy, BookCopy.book_id == Book.id).join(
            Loan, Loan.copy_id == BookCopy.id).where(Loan.id == f.loan_id))
        out.append({"id": f.id, "library_id": f.library_id, "loan_id": f.loan_id, "member_id": member.id,
                    "member_name": member.full_name, "book_title": title, "amount": f.amount, "reason": f.reason,
                    "status": f.status, "created_at": f.created_at.isoformat(),
                    "paid_at": f.paid_at.isoformat() if f.paid_at else None, "note": f.note})
    return out


# GET /api/fines - student (own), librarian (own branch) or superadmin (read-only) - fines with the unpaid total.
@router.get("")
def list_fines(status: str | None = Query(None, pattern="^(unpaid|paid|waived)$"), member_id: int | None = None,
               library_id: int | None = None, paging: tuple[int, int] = Depends(pagination),
               ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Fines in scope; students are pinned to their own member id."""
    stmt = scoped(select(Fine), Fine, ctx, library_id)
    if ctx.role == "student":
        stmt = stmt.where(Fine.member_id == student_member(db, ctx).id)
    elif member_id:
        stmt = stmt.where(Fine.member_id == member_id)
    if status:
        stmt = stmt.where(Fine.status == status)
    unpaid_rows = stmt.where(Fine.status == "unpaid").subquery()
    unpaid = db.scalar(select(func.coalesce(func.sum(unpaid_rows.c.amount), 0)))
    rows, total = page_of(db, stmt.order_by(Fine.created_at.desc(), Fine.id.desc()), *paging)
    return {"items": fine_rows(db, [r[0] for r in rows]), "total": total, "unpaid_total": int(unpaid or 0),
            "page": paging[0], "page_size": paging[1]}


# POST /api/fines/{id}/pay - librarian - records that the fine was paid at the desk.
@router.post("/{fine_id}/pay")
def pay(fine_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Mark paid (audited)."""
    return fine_rows(db, [circulation.pay_fine(db, library_id=ctx.library_id, fine_id=fine_id, user_id=ctx.user_id)])[0]


# POST /api/fines/{id}/waive - librarian - waives an unpaid fine; a note is required (audited).
@router.post("/{fine_id}/waive")
def waive(fine_id: int, body: WaiveIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Waive with a reason."""
    return fine_rows(db, [circulation.waive_fine(db, library_id=ctx.library_id, fine_id=fine_id, user_id=ctx.user_id,
                                                 note=body.note)])[0]
