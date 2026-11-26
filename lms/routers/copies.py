"""Book copies (physical items with barcodes): staff list/look up; librarians add and update."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.core.audit import audit
from lms.core.deps import Ctx, pagination, require_librarian, require_staff
from lms.core.errors import NotFound, RuleError, commit_or_conflict, flush_or_conflict
from lms.core.scope import as_dict, fetch, page_of, scoped
from lms.db import get_db
from lms.models import Book, BookCopy, Loan, Member
from lms.schemas.catalog import CopyIn, CopyUpdate

router = APIRouter(prefix="/api/copies", tags=["copies"])


def copy_out(db: Session, copies: list[BookCopy]) -> list[dict]:
    """Serialise copies with book title and (when issued) the current borrower and due date."""
    ids = [c.id for c in copies]
    loans = {}
    if ids:
        for loan, member in db.execute(select(Loan, Member).join(Member, Member.id == Loan.member_id)
                                       .where(Loan.copy_id.in_(ids), Loan.status == "active")):
            loans[loan.copy_id] = {"loan_id": loan.id, "member": member.full_name, "roll_no": member.roll_no,
                                   "due_date": loan.due_date.isoformat()}
    titles = as_dict(db.execute(select(Book.id, Book.title).where(Book.id.in_({c.book_id for c in copies})))) if ids else {}
    return [{"id": c.id, "library_id": c.library_id, "book_id": c.book_id, "book_title": titles.get(c.book_id),
             "barcode": c.barcode, "shelf": c.shelf, "condition": c.condition, "status": c.status,
             "current_loan": loans.get(c.id)} for c in copies]


# GET /api/copies - librarian (own branch) or superadmin (read-only) - list copies filtered by book/status/barcode text.
@router.get("")
def list_copies(book_id: int | None = None, status: str | None = None, q: str | None = None,
                library_id: int | None = None, paging: tuple[int, int] = Depends(pagination),
                ctx: Ctx = Depends(require_staff), db: Session = Depends(get_db)) -> dict:
    """Copies in scope, ordered by barcode."""
    stmt = scoped(select(BookCopy), BookCopy, ctx, library_id)
    if book_id:
        stmt = stmt.where(BookCopy.book_id == book_id)
    if status:
        stmt = stmt.where(BookCopy.status == status)
    if q:
        stmt = stmt.where(BookCopy.barcode.ilike(f"%{q.strip()}%"))
    rows, total = page_of(db, stmt.order_by(BookCopy.barcode), *paging)
    return {"items": copy_out(db, [r[0] for r in rows]), "total": total, "page": paging[0], "page_size": paging[1]}


# GET /api/copies/by-barcode/{barcode} - librarian - finds one copy by barcode (used by the issue/return screen).
@router.get("/by-barcode/{barcode}")
def copy_by_barcode(barcode: str, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """The copy with this barcode in the librarian's branch, or 404."""
    copy = db.scalar(select(BookCopy).where(BookCopy.library_id == ctx.library_id, BookCopy.barcode == barcode.strip()))
    if copy is None:
        raise NotFound("Copy")
    return copy_out(db, [copy])[0]


# POST /api/copies - librarian - adds a copy of a book (barcode unique inside the branch).
@router.post("", status_code=201)
def create_copy(body: CopyIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Add the copy as 'available'."""
    book = fetch(db, Book, body.book_id, ctx, what="Book")
    copy = BookCopy(library_id=ctx.library_id, book_id=book.id, barcode=body.barcode.strip(), shelf=body.shelf,
                    condition=body.condition, status="available")
    db.add(copy)
    flush_or_conflict(db, "This barcode already exists in this library")
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="copy.create", entity="copy", entity_id=copy.id,
          detail={"barcode": copy.barcode})
    commit_or_conflict(db, "This barcode already exists in this library")
    return copy_out(db, [copy])[0]


# PATCH /api/copies/{id} - librarian - changes shelf/condition or marks the copy damaged/lost/withdrawn/available.
@router.patch("/{copy_id}")
def update_copy(copy_id: int, body: CopyUpdate, ctx: Ctx = Depends(require_librarian),
                db: Session = Depends(get_db)) -> dict:
    """Update a copy; a copy that is on loan or held for a reservation cannot change status here."""
    copy = fetch(db, BookCopy, copy_id, ctx, what="Copy")
    changes = body.model_dump(exclude_unset=True)
    if "status" in changes and copy.status in ("issued", "reserved"):
        raise RuleError("This copy is on loan or reserved. Return or cancel first.")
    for key, value in changes.items():
        setattr(copy, key, value)
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="copy.update", entity="copy", entity_id=copy.id,
          detail=changes)
    db.commit()
    return copy_out(db, [copy])[0]
