"""Books: catalogue search with availability for everyone in the branch; librarians create, edit and soft-delete."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from lms.core.audit import audit
from lms.core.deps import Ctx, current_ctx, pagination, require_librarian
from lms.core.errors import NotFound, RuleError, commit_or_conflict, flush_or_conflict
from lms.core.scope import fetch, page_of, scoped
from lms.db import get_db
from lms.models import Author, Book, BookAuthor, BookCopy, Category, KnowledgeDocument, Loan
from lms.schemas.catalog import BookIn, BookUpdate
from lms.services.catalog import availability, availability_label

router = APIRouter(prefix="/api/books", tags=["books"])


def _book_dict(book: Book, info: dict) -> dict:
    """Serialise a book with its authors, category and availability (dates as ISO strings)."""
    return {"id": book.id, "library_id": book.library_id, "title": book.title, "isbn": book.isbn,
            "publisher": book.publisher, "year": book.year, "language": book.language, "price": book.price,
            "category_id": book.category_id, "category": book.category.name if book.category else None,
            "description": book.description,
            "authors": [{"id": a.id, "name": a.name} for a in book.authors],
            "availability": {**info, "earliest_due": info["earliest_due"].isoformat() if info["earliest_due"] else None,
                             "label": availability_label(info)}}


def _check_refs(db: Session, ctx: Ctx, category_id: int | None, author_ids: list[int] | None) -> list[Author]:
    """Category and authors must exist in the caller's library (foreign ids behave like 'not found')."""
    if category_id is not None:
        fetch(db, Category, category_id, ctx, what="Category")
    authors = [fetch(db, Author, a, ctx, what="Author") for a in dict.fromkeys(author_ids or [])]
    return authors


def _load(db: Session, ctx: Ctx, book_id: int, library_id: int | None = None) -> Book:
    """Load a live book in scope with authors and category."""
    book = db.scalar(scoped(select(Book).where(Book.id == book_id, Book.is_deleted.is_(False)).options(
        selectinload(Book.authors), selectinload(Book.category)), Book, ctx, library_id))
    if book is None:
        raise NotFound("Book")
    return book


# GET /api/books - any role (own library; superadmin may pass library_id) - search by title/author/ISBN + filters + availability.
@router.get("")
def list_books(q: str | None = None, category_id: int | None = None, language: str | None = None,
               available_only: bool = False, library_id: int | None = None,
               paging: tuple[int, int] = Depends(pagination), ctx: Ctx = Depends(current_ctx),
               db: Session = Depends(get_db)) -> dict:
    """Paginated catalogue; every row carries copies free, earliest due date and queue length."""
    stmt = scoped(select(Book).where(Book.is_deleted.is_(False)), Book, ctx, library_id).options(
        selectinload(Book.authors), selectinload(Book.category))
    if q:
        like = f"%{q.strip()}%"
        by_author = select(BookAuthor.book_id).join(Author, Author.id == BookAuthor.author_id).where(Author.name.ilike(like))
        stmt = stmt.where(or_(Book.title.ilike(like), Book.isbn.ilike(like), Book.id.in_(by_author)))
    if category_id:
        stmt = stmt.where(Book.category_id == category_id)
    if language:
        stmt = stmt.where(Book.language == language)
    if available_only:
        stmt = stmt.where(Book.id.in_(select(BookCopy.book_id).where(BookCopy.status == "available")))
    rows, total = page_of(db, stmt.order_by(Book.title), *paging)
    books = [r[0] for r in rows]
    info = availability(db, [b.id for b in books], scoped_library(ctx, library_id))
    return {"items": [_book_dict(b, info[b.id]) for b in books], "total": total, "page": paging[0],
            "page_size": paging[1]}


def scoped_library(ctx: Ctx, requested: int | None) -> int | None:
    """Library id used for the availability queries (None = all, superadmin only)."""
    return requested if ctx.role == "superadmin" else ctx.library_id


# GET /api/books/{id} - any role (own library) - book details: summary, contents, author bios, reviews, availability.
@router.get("/{book_id}")
def book_details(book_id: int, library_id: int | None = None, ctx: Ctx = Depends(current_ctx),
                 db: Session = Depends(get_db)) -> dict:
    """The book plus its knowledge documents, for the 'Book details' page."""
    book = _load(db, ctx, book_id, library_id)
    info = availability(db, [book.id], book.library_id)[book.id]
    docs = list(db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.book_id == book.id)))
    bios = list(db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.author_id.in_([a.id for a in book.authors]))))
    pick = lambda t: next((d.content for d in docs if d.doc_type == t), None)  # noqa: E731
    out = _book_dict(book, info)
    out["knowledge"] = {"summary": pick("summary"), "table_of_contents": pick("table_of_contents"),
                        "reviews": [d.content for d in docs if d.doc_type == "review"],
                        "author_bios": [{"title": d.title, "content": d.content} for d in bios]}
    return out


# POST /api/books - librarian - creates a book (ISBN unique inside the branch).
@router.post("", status_code=201)
def create_book(body: BookIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Create the book and link its authors."""
    authors = _check_refs(db, ctx, body.category_id, body.author_ids)
    book = Book(library_id=ctx.library_id, **body.model_dump(exclude={"author_ids"}))
    db.add(book)
    flush_or_conflict(db, "A book with this ISBN already exists in this library")
    for a in authors:
        db.add(BookAuthor(book_id=book.id, author_id=a.id, library_id=ctx.library_id))
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="book.create", entity="book", entity_id=book.id,
          detail={"title": book.title, "isbn": book.isbn})
    commit_or_conflict(db, "A book with this ISBN already exists in this library")
    db.expire_all()
    book = _load(db, ctx, book.id)
    return _book_dict(book, availability(db, [book.id], ctx.library_id)[book.id])


# PATCH /api/books/{id} - librarian - updates a book (only the fields sent).
@router.patch("/{book_id}")
def update_book(book_id: int, body: BookUpdate, ctx: Ctx = Depends(require_librarian),
                db: Session = Depends(get_db)) -> dict:
    """Update fields and, when author_ids is sent, replace the author links."""
    book = _load(db, ctx, book_id)
    changes = body.model_dump(exclude_unset=True)
    author_ids = changes.pop("author_ids", None)
    authors = _check_refs(db, ctx, changes.get("category_id"), author_ids)
    for key, value in changes.items():
        setattr(book, key, value)
    if author_ids is not None:
        db.query(BookAuthor).filter(BookAuthor.book_id == book.id).delete()
        for a in authors:
            db.add(BookAuthor(book_id=book.id, author_id=a.id, library_id=ctx.library_id))
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="book.update", entity="book", entity_id=book.id,
          detail=changes)
    commit_or_conflict(db, "A book with this ISBN already exists in this library")
    db.expire_all()
    book = _load(db, ctx, book_id)
    return _book_dict(book, availability(db, [book.id], ctx.library_id)[book.id])


# DELETE /api/books/{id} - librarian - soft-deletes a book (refused while a copy is on loan); free copies are withdrawn.
@router.delete("/{book_id}")
def delete_book(book_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Hide the book from the catalogue; history stays."""
    book = _load(db, ctx, book_id)
    active = db.scalar(select(func.count()).select_from(Loan).join(BookCopy, Loan.copy_id == BookCopy.id)
                       .where(BookCopy.book_id == book.id, Loan.status == "active"))
    if active:
        raise RuleError("A copy of this book is still on loan")
    book.is_deleted = True
    db.query(BookCopy).filter(BookCopy.book_id == book.id, BookCopy.status == "available").update(
        {"status": "withdrawn"})
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="book.deactivate", entity="book", entity_id=book.id)
    db.commit()
    return {"deleted": True}
