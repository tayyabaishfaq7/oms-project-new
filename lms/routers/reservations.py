"""Reservations: students join/cancel their own queue places; librarians manage any in their branch."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.core.deps import Ctx, current_ctx, pagination
from lms.core.errors import NotFound
from lms.core.scope import page_of, scoped, student_member
from lms.core.time import local_today
from lms.db import get_db
from lms.models import Book, BookCopy, Member, Reservation
from lms.schemas.circulation import ReserveIn
from lms.services import reservations as svc

router = APIRouter(prefix="/api/reservations", tags=["reservations"])


def reservation_rows(db: Session, items: list[Reservation], show_barcode: bool) -> list[dict]:
    """Serialise reservations with names, queue position and (for staff) the held copy's barcode."""
    out = []
    for r in items:
        book, member = db.get(Book, r.book_id), db.get(Member, r.member_id)
        copy = db.get(BookCopy, r.copy_id) if (r.copy_id and show_barcode) else None
        out.append({"id": r.id, "library_id": r.library_id, "book_id": book.id, "book_title": book.title,
                    "member_id": member.id, "member_name": member.full_name, "status": r.status,
                    "position": svc.queue_position(db, r), "ready_until": r.ready_until.isoformat() if r.ready_until else None,
                    "copy_barcode": copy.barcode if copy else None, "created_at": r.created_at.isoformat()})
    return out


# GET /api/reservations - student (own), librarian (own branch) or superadmin (read-only) - reservation list.
@router.get("")
def list_reservations(status: str | None = Query(None, pattern="^(waiting|ready|fulfilled|cancelled|expired)$"),
                      book_id: int | None = None, library_id: int | None = None,
                      paging: tuple[int, int] = Depends(pagination), ctx: Ctx = Depends(current_ctx),
                      db: Session = Depends(get_db)) -> dict:
    """Reservations in scope (expired holds are processed first so the list is current)."""
    if ctx.role != "superadmin":
        svc.expire_ready(db, ctx.library_id, local_today())
        db.commit()
    stmt = scoped(select(Reservation), Reservation, ctx, library_id)
    if ctx.role == "student":
        stmt = stmt.where(Reservation.member_id == student_member(db, ctx).id)
    if status:
        stmt = stmt.where(Reservation.status == status)
    if book_id:
        stmt = stmt.where(Reservation.book_id == book_id)
    rows, total = page_of(db, stmt.order_by(Reservation.created_at.desc(), Reservation.id.desc()), *paging)
    return {"items": reservation_rows(db, [r[0] for r in rows], ctx.role != "student"), "total": total,
            "page": paging[0], "page_size": paging[1]}


# POST /api/reservations - student (for themselves) or librarian (member_id required) - joins the queue of a book that is fully out.
@router.post("", status_code=201)
def create(body: ReserveIn, ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Join the queue; students can only reserve for their own profile."""
    if ctx.role == "superadmin":
        raise NotFound("Reservation")  # read-only role
    if ctx.role == "student":
        member_id = student_member(db, ctx).id
    elif body.member_id is None:
        raise NotFound("Member")
    else:
        member_id = body.member_id
    res = svc.create_reservation(db, library_id=ctx.library_id, book_id=body.book_id, member_id=member_id,
                                 actor_id=ctx.user_id, today=local_today())
    return reservation_rows(db, [res], ctx.role != "student")[0]


# DELETE /api/reservations/{id} - student (own) or librarian (branch) - cancels an open reservation.
@router.delete("/{reservation_id}")
def cancel(reservation_id: int, ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Cancel; a held copy moves on to the next person in the queue."""
    if ctx.role == "superadmin":
        raise NotFound("Reservation")
    stmt = select(Reservation).where(Reservation.id == reservation_id, Reservation.library_id == ctx.library_id)
    if ctx.role == "student":
        stmt = stmt.where(Reservation.member_id == student_member(db, ctx).id)
    res = db.scalar(stmt)
    if res is None:
        raise NotFound("Reservation")
    svc.cancel_reservation(db, res=res, actor_id=ctx.user_id, today=local_today())
    return {"cancelled": True}
