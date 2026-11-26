"""The agent's allow-listed, tenant-scoped read and confirmation-gated write tools."""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from lms.core.deps import Ctx
from lms.core.errors import NotFound
from lms.core.scope import scoped, student_member
from lms.core.time import local_today, now_utc
from lms.models import Author, Book, BookAuthor, BookCopy, Loan, Member, PendingAction
from lms.rag.retriever import retrieve
from lms.services import circulation, reservations

MAX_TOOL_ROWS = 25
_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_catalog": {
        "description": "Search the caller's authorized library catalog by title, ISBN, or author.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                       "required": ["query"]},
    },
    "search_library_knowledge": {
        "description": "Search library policies, FAQs, book guides, and other indexed knowledge.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
    "get_member_status": {
        "description": "Get borrowing eligibility and balances for the caller or an authorized member.",
        "parameters": {"type": "object", "properties": {"member_id": {"type": "integer"}}},
    },
    "get_overdue_loans": {
        "description": "List overdue loans visible to the caller, with a hard row limit.",
        "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}}},
    },
    "request_book_reservation": {
        "description": "Request a reservation. The server stages it and requires a separate user confirmation.",
        "parameters": {"type": "object", "properties": {"book_id": {"type": "integer"},
                                                         "member_id": {"type": "integer"}},
                       "required": ["book_id"]},
    },
    "request_loan_renewal": {
        "description": "Request a loan renewal. The server stages it and requires a separate user confirmation.",
        "parameters": {"type": "object", "properties": {"loan_id": {"type": "integer"}},
                       "required": ["loan_id"]},
    },
}


def tool_definitions(ctx: Ctx) -> list[dict[str, Any]]:
    """Only expose tools appropriate to this authenticated role."""
    allowed = ["search_catalog", "search_library_knowledge", "get_member_status", "get_overdue_loans"]
    if ctx.role != "superadmin":
        allowed.extend(("request_book_reservation", "request_loan_renewal"))
    return [{"name": name, **_TOOL_SCHEMAS[name]} for name in allowed]


def _stage_write(db: Session, ctx: Ctx, conversation_id: str, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    token = secrets.token_urlsafe(32)
    pending = PendingAction(
        conversation_id=conversation_id,
        user_id=ctx.user_id,
        request_hash=hashlib.sha256(token.encode()).hexdigest(),
        action=action,
        payload=json.dumps({"library_id": ctx.library_id, **payload}, sort_keys=True),
        turn_no=1,
        status="pending",
    )
    db.add(pending)
    db.commit()
    return {"confirmation_required": True, "confirmation_token": token, "action": action, "details": payload}


def execute_tool(db: Session, ctx: Ctx, conversation_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Dispatch only registered tools; SQL access is composed from fixed ORM queries, never model SQL."""
    if name == "search_catalog":
        query = str(args.get("query", "")).strip()
        if not query:
            return {"items": []}
        limit = min(max(int(args.get("limit", 10)), 1), MAX_TOOL_ROWS)
        pattern = f"%{query}%"
        stmt = scoped(select(Book).where(Book.is_deleted.is_(False)), Book, ctx)
        author_match = select(BookAuthor.book_id).join(Author, Author.id == BookAuthor.author_id).where(
            Author.name.ilike(pattern), Author.library_id == Book.library_id,
        )
        books = db.scalars(stmt.where(
            (Book.title.ilike(pattern)) | (Book.isbn.ilike(pattern)) | Book.id.in_(author_match)
        ).order_by(Book.title).limit(limit)).all()
        return {"items": [{"id": book.id, "title": book.title, "isbn": book.isbn,
                           "authors": [author.name for author in book.authors],
                           "library_id": book.library_id} for book in books]}
    if name == "search_library_knowledge":
        query = str(args.get("query", "")).strip()
        if not query:
            return {"results": []}
        return {"results": [result.__dict__ for result in retrieve(query, library_id=ctx.library_id)]}
    if name == "get_member_status":
        if ctx.role == "student":
            member = student_member(db, ctx)
        else:
            member_id = args.get("member_id")
            if member_id is None:
                raise NotFound("Member")
            member = db.scalar(scoped(select(Member).where(Member.id == int(member_id),
                                                           Member.is_deleted.is_(False)), Member, ctx))
            if member is None:
                raise NotFound("Member")
        return {"member_id": member.id, "name": member.full_name,
                **circulation.member_standing(db, member, local_today())}
    if name == "get_overdue_loans":
        limit = min(max(int(args.get("limit", 10)), 1), MAX_TOOL_ROWS)
        stmt = scoped(select(Loan).where(Loan.status == "active", Loan.due_date < local_today()), Loan, ctx)
        if ctx.role == "student":
            stmt = stmt.where(Loan.member_id == student_member(db, ctx).id)
        loans = db.scalars(stmt.order_by(Loan.due_date).limit(limit)).all()
        rows = []
        for loan in loans:
            copy = db.get(BookCopy, loan.copy_id)
            book = db.get(Book, copy.book_id)
            member = db.get(Member, loan.member_id)
            rows.append({"loan_id": loan.id, "title": book.title, "barcode": copy.barcode,
                         "member": member.full_name, "due_date": loan.due_date.isoformat()})
        return {"items": rows}
    if name == "request_book_reservation":
        if ctx.role == "superadmin":
            raise NotFound("Reservation")
        member_id = student_member(db, ctx).id if ctx.role == "student" else args.get("member_id")
        if member_id is None:
            raise NotFound("Member")
        book_id = int(args["book_id"])
        book = db.scalar(scoped(select(Book).where(Book.id == book_id, Book.is_deleted.is_(False)), Book, ctx))
        member = db.scalar(scoped(select(Member).where(Member.id == int(member_id),
                                                       Member.is_deleted.is_(False)), Member, ctx))
        if book is None or member is None:
            raise NotFound("Book or member")
        return _stage_write(db, ctx, conversation_id, "reservation.create",
                            {"book_id": book.id, "member_id": member.id})
    if name == "request_loan_renewal":
        if ctx.role == "superadmin":
            raise NotFound("Loan")
        stmt = scoped(select(Loan).where(Loan.id == int(args["loan_id"])), Loan, ctx)
        if ctx.role == "student":
            stmt = stmt.where(Loan.member_id == student_member(db, ctx).id)
        loan = db.scalar(stmt)
        if loan is None:
            raise NotFound("Loan")
        return _stage_write(db, ctx, conversation_id, "loan.renew",
                            {"loan_id": loan.id})
    raise ValueError(f"Unregistered agent tool: {name}")


def confirm_pending_action(db: Session, ctx: Ctx, confirmation_token: str) -> dict[str, Any]:
    """Execute a pending write only when its owner supplies the exact one-time confirmation token."""
    token_hash = hashlib.sha256(confirmation_token.encode()).hexdigest()
    pending = db.scalar(select(PendingAction).where(
        PendingAction.user_id == ctx.user_id,
        PendingAction.request_hash == token_hash,
        PendingAction.status == "pending",
    ))
    if pending is None:
        raise NotFound("Pending action")
    if now_utc() - pending.created_at > timedelta(minutes=15):
        pending.status = "expired"
        db.commit()
        raise NotFound("Pending action")
    payload = json.loads(pending.payload)
    if payload.get("library_id") != ctx.library_id or ctx.role == "superadmin":
        raise NotFound("Pending action")
    claimed = db.execute(update(PendingAction).where(
        PendingAction.id == pending.id, PendingAction.status == "pending",
        PendingAction.request_hash == token_hash,
    ).values(status="processing")).rowcount
    if claimed != 1:
        db.rollback()
        raise NotFound("Pending action")
    db.commit()
    if pending.action == "reservation.create":
        result = reservations.create_reservation(
            db, library_id=ctx.library_id, book_id=payload["book_id"], member_id=payload["member_id"],
            actor_id=ctx.user_id, today=local_today(),
        )
        output = {"reservation_id": result.id, "status": result.status}
    elif pending.action == "loan.renew":
        member_id = student_member(db, ctx).id if ctx.role == "student" else None
        result = circulation.renew_loan(
            db, library_id=ctx.library_id, loan_id=payload["loan_id"], user_id=ctx.user_id,
            today=local_today(), only_member_id=member_id,
        )
        output = {"loan_id": result.id, "due_date": result.due_date.isoformat()}
    else:
        raise ValueError(f"Unsupported pending action: {pending.action}")
    pending.status = "done"
    db.commit()
    return output
