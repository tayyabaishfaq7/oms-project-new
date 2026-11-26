"""Categories: everyone in the branch can list; librarians create, rename and delete (only when empty)."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from lms.core.audit import audit
from lms.core.deps import Ctx, current_ctx, require_librarian
from lms.core.errors import RuleError, commit_or_conflict, flush_or_conflict
from lms.core.scope import as_dict, fetch, scoped
from lms.db import get_db
from lms.models import Book, Category
from lms.schemas.catalog import CategoryIn

router = APIRouter(prefix="/api/categories", tags=["categories"])


# GET /api/categories - any role (own library; superadmin may pass library_id) - categories with book counts.
@router.get("")
def list_categories(library_id: int | None = None, ctx: Ctx = Depends(current_ctx), db: Session = Depends(get_db)) -> list[dict]:
    """Categories in scope, each with the number of live books."""
    counts = as_dict(db.execute(scoped(select(Book.category_id, func.count()).where(Book.is_deleted.is_(False)), Book,
                                       ctx, library_id).group_by(Book.category_id)))
    cats = db.scalars(scoped(select(Category), Category, ctx, library_id).order_by(Category.name))
    return [{"id": c.id, "library_id": c.library_id, "name": c.name, "books": counts.get(c.id, 0)} for c in cats]


# POST /api/categories - librarian - creates a category.
@router.post("", status_code=201)
def create_category(body: CategoryIn, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Create a category in the librarian's branch."""
    cat = Category(library_id=ctx.library_id, name=body.name.strip())
    db.add(cat)
    flush_or_conflict(db, "A category with this name already exists")
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="category.create", entity="category", entity_id=cat.id)
    commit_or_conflict(db, "A category with this name already exists")
    return {"id": cat.id, "name": cat.name}


# PATCH /api/categories/{id} - librarian - renames a category.
@router.patch("/{category_id}")
def rename_category(category_id: int, body: CategoryIn, ctx: Ctx = Depends(require_librarian),
                    db: Session = Depends(get_db)) -> dict:
    """Rename inside the branch."""
    cat = fetch(db, Category, category_id, ctx, what="Category")
    cat.name = body.name.strip()
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="category.update", entity="category", entity_id=cat.id)
    commit_or_conflict(db, "A category with this name already exists")
    return {"id": cat.id, "name": cat.name}


# DELETE /api/categories/{id} - librarian - deletes an empty category.
@router.delete("/{category_id}")
def delete_category(category_id: int, ctx: Ctx = Depends(require_librarian), db: Session = Depends(get_db)) -> dict:
    """Refuse while live books use the category."""
    cat = fetch(db, Category, category_id, ctx, what="Category")
    if db.scalar(select(func.count()).select_from(Book).where(Book.category_id == cat.id, Book.is_deleted.is_(False))):
        raise RuleError("This category still has books")
    db.delete(cat)
    audit(db, library_id=ctx.library_id, user_id=ctx.user_id, action="category.delete", entity="category", entity_id=cat.id)
    db.commit()
    return {"deleted": True}
