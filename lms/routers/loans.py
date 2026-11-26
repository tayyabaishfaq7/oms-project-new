"""Loans: issue, return, renew, mark lost, list (students see only their own) and borrowing eligibility."""
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from lms.core.deps import Ctx, current_ctx, pagination, require_librarian, require_staff
from lms.core.errors import NotFound
from lms.core.scope import page_of, scoped, student_member
from lms.core.time import local_today
from lms.db import get_db
from lms.models import Book, BookCopy, Loan, Member
from lms.schemas.circulation import IssueIn, ReturnIn
from lms.services import circulation
from lms.services.fines import days_overdue, late_fine

router = APIRouter(prefix="/api/loans", tags=["loans"])


def loan_rows(db: Session, loans: list[Loan]) -> list[dict]:
    """Serialise loans with book, borrower, overdue days and the fine accrued so far (computed by code)."""
    today = local_today()
    if not loans:
        return []
    info = {l.id: (c, b, m) for l, c, b, m in db.execute(
        select(Loan, BookCopy, Book, Member).join(BookCopy, BookCopy.id == Loan.copy_id)
        .join(Book, Book.id == BookCopy.book_id).join(Member, Member.id == Loan.member_id)
        .where(Loan.id.in_([l.id for l in loans])))}
    out = []
    for loan in loans:
        copy, book, member = info[loan.id]
        overdue = days_overdue(loan.due_date, today) if loan.status == "active" else 0
        out.append({"id": loan.id, "library_id": loan.library_id, "copy_id": copy.id, "barcode": copy.barcode,
                    "book_id": book.id, "book_title": book.title, "member_id": member.id,
                    "member_name": member.full_name, "roll_no": member.roll_no,
                    "issue_date": loan.issue_date.isoformat(), "due_date": loan.due_date.isoformat(),
                    "return_date": loan.return_date.isoformat() if loan.return_date else None,
                    "renew_count": loan.renew_count, "status": loan.status, "overdue_days": overdue,
                    "days_left": (loan.due_date - today).days if loan.status == "active" else None,
                    "fine_accrued": late_fine(loan.due_date, today, book.price) if overdue else 0})
    return out


# GET /api/loans - student (own loans only), librarian (own branch) or superadmin (read-only) - filtered loan list.
@router.get("")
def list_loans(status: str | None = Query(None, pattern="^(active|returned|lost|overdue)$"), member_id: int | None = None,
               due_within_days: int | None = Query(None, ge=0, le=365), q: str | None = None,
               library_id: int | None = None, paging: tuple[int, int] = Depends(pagination),
               ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Loans in scope; students are pinned to their own member id whatever they ask for."""
    today = local_today()
    stmt = scoped(select(Loan), Loan, ctx, library_id)
    if ctx.role == "student":
        stmt = stmt.where(Loan.member_id == student_member(db, ctx).id)
    elif member_id:
        stmt = stmt.where(Loan.member_id == member_id)
    if status == "overdue":
        stmt = stmt.where(Loan.status == "active", Loan.due_date < today)
    elif status:
        stmt = stmt.where(Loan.status == status)
    if due_within_days is not None:
        stmt = stmt.where(Loan.status == "active", Loan.due_date <= today + timedelta(days=due_within_days))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Loan.id.in_(select(Loan.id).join(BookCopy, BookCopy.id == Loan.copy_id)
                                      .join(Book, Book.id == BookCopy.book_id).join(Member, Member.id == Loan.member_id)
                                      .where(or_(Book.title.ilike(like), Member.full_name.ilike(like),
                                                 Member.roll_no.ilike(like), BookCopy.barcode.ilike(like)))))
    order = Loan.due_date.asc() if status in ("active", "overdue") else Loan.issue_date.desc()
    rows, total = page_of(db, stmt.order_by(order, Loan.id.desc()), *paging)
    return {"items": loan_rows(db, [r[0] for r in rows]), "total": total, "page": paging[0], "page_size": paging[1]}


# GET /api/loans/eligibility - librarian (own branch) - can this member borrow now? facts + blocking reasons.
@router.get("/eligibility")
def eligibility(member_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Standing of a member for the issue screen."""
    member = db.scalar(select(Member).where(Member.id == member_id, Member.library_id == ctx.library_id,
                                            Member.is_deleted.is_(False)))
    if member is None:
        raise NotFound("Member")
    return {"member_id": member.id, "member_name": member.full_name, **circulation.member_standing(db, member, local_today())}


# POST /api/loans/issue - librarian - lends a copy (by barcode) to a member after checking every rule.
@router.post("/issue", status_code=201)
def issue(body: IssueIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Issue in one transaction; rule violations come back as 409 with a clear message."""
    loan = circulation.issue_loan(db, library_id=ctx.library_id, member_id=body.member_id, barcode=body.barcode,
                                  issued_by=ctx.user_id, today=local_today())
    return loan_rows(db, [loan])[0]


# POST /api/loans/return - librarian - takes a copy back; creates the late/damage fine and serves the queue.
@router.post("/return")
def return_copy(body: ReturnIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Return in one transaction; the response lists fines created and any reservation now ready."""
    result = circulation.return_loan(db, library_id=ctx.library_id, barcode=body.barcode, user_id=ctx.user_id,
                                     today=local_today(), damaged=body.damaged, damage_amount=body.damage_amount)
    ready = result["ready_reservation"]
    return {"loan": loan_rows(db, [result["loan"]])[0],
            "fines": [{"id": f.id, "reason": f.reason, "amount": f.amount} for f in result["fines"]],
            "ready_reservation": {"id": ready.id, "member_id": ready.member_id, "ready_until": ready.ready_until.isoformat()}
            if ready else None}


# POST /api/loans/{id}/renew - student (own loan) or librarian (any loan in the branch) - extends the due date by 7 days.
@router.post("/{loan_id}/renew")
def renew(loan_id: int, ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Renew if the rules allow (max 2 times, not overdue, nobody waiting)."""
    only = student_member(db, ctx).id if ctx.role == "student" else None
    if ctx.role == "superadmin":
        raise NotFound("Loan")  # read-only role: behaves as if the action does not exist
    loan = circulation.renew_loan(db, library_id=ctx.library_id, loan_id=loan_id, user_id=ctx.user_id,
                                  today=local_today(), only_member_id=only)
    return loan_rows(db, [loan])[0]


# POST /api/loans/{id}/lost - librarian - marks a lent copy as lost and creates the lost-book fine (price + fee).
@router.post("/{loan_id}/lost")
def lost(loan_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Mark lost; the fine amount is computed by code."""
    result = circulation.mark_lost(db, library_id=ctx.library_id, loan_id=loan_id, user_id=ctx.user_id)
    return {"loan": loan_rows(db, [result["loan"]])[0], "fine": {"id": result["fine"].id, "amount": result["fine"].amount}}
