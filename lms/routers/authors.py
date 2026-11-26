"""Authors: everyone in the branch can search; librarians create, rename and delete (only when they have no books)."""
from fastapi import APIRouter, Depends
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from lms.core.audit import audit
from lms.core.deps import Ctx, current_ctx, pagination, require_librarian
from lms.core.errors import RuleError
from lms.core.scope import fetch, page_of, scoped
from lms.db import get_db
from lms.models import Author, BookAuthor, KnowledgeDocument
from lms.schemas.catalog import AuthorIn

router = APIRouter(prefix="/api/authors", tags=["authors"])


# GET /api/authors - any role (own library; superadmin may pass library_id) - search authors by name.
@router.get("")
def list_authors(q: str | None = None, library_id: int | None = None, paging: tuple[int, int] = Depends(pagination),
                 ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> dict:
    """Authors in scope, alphabetical."""
    stmt = scoped(select(Author), Author, ctx, library_id)
    if q:
        stmt = stmt.where(Author.name.ilike(f"%{q.strip()}%"))
    rows, total = page_of(db, stmt.order_by(Author.name), *paging)
    return {"items": [{"id": r[0].id, "library_id": r[0].library_id, "name": r[0].name} for r in rows], "total": total,
            "page": paging[0], "page_size": paging[1]}


# POST /api/authors - librarian - creates an author.
@router.post("", status_code=201)
def create_author(body: AuthorIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Create an author in the librarian's branch."""
    author = Author(library_id=ctx.library_id, name=body.name.strip())
    db.add(author)
    db.flush()
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="author.create", entity="author", entity_id=author.id)
    db.commit()
    return {"id": author.id, "name": author.name}


# PATCH /api/authors/{id} - librarian - renames an author.
@router.patch("/{author_id}")
def rename_author(author_id: int, body: AuthorIn, ctx: Ctx = Depends(require_librarian),
                  db: Session = Depends(get_db)) -> dict:
    """Rename inside the branch."""
    author = fetch(db, Author, author_id, ctx, what="Author")
    author.name = body.name.strip()
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="author.update", entity="author", entity_id=author.id)
    db.commit()
    return {"id": author.id, "name": author.name}


# DELETE /api/authors/{id} - librarian - deletes an author who has no books.
@router.delete("/{author_id}")
def delete_author(author_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Refuse while any book is linked to the author."""
    author = fetch(db, Author, author_id, ctx, what="Author")
    if db.scalar(select(BookAuthor.book_id).where(BookAuthor.author_id == author.id).limit(1)):
        raise RuleError("This author still has books")
    # The author's biography document goes with them (the next reindex removes its chunks).
    db.execute(delete(KnowledgeDocument).where(KnowledgeDocument.author_id == author.id))
    db.delete(author)
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="author.delete", entity="author", entity_id=author.id)
    db.commit()
    return {"deleted": True}
