"""Tenant scoping helpers: every query is filtered by the caller's library; foreign ids look like 'not found'."""
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from lms.core.deps import Ctx
from lms.core.errors import NotFound
from lms.models import Member


def scope_library_id(ctx: Ctx, requested: int | None = None) -> int | None:
    """Library to filter by. Staff and students are pinned to their own; the superadmin may pick one or see all."""
    if ctx.role == "superadmin":
        return requested
    return ctx.library_id


def scoped(stmt: Select, model: Any, ctx: Ctx, requested: int | None = None) -> Select:
    """Add the library filter to a SELECT for a model that has library_id."""
    lib = scope_library_id(ctx, requested)
    return stmt if lib is None else stmt.where(model.library_id == lib)


def fetch(db: Session, model: Any, row_id: int, ctx: Ctx, requested: int | None = None, what: str = "Record"):
    """Load one row inside the caller's scope; missing, soft-deleted or foreign rows all raise NotFound."""
    row = db.scalar(scoped(select(model).where(model.id == row_id), model, ctx, requested))
    if row is None or getattr(row, "is_deleted", False):
        raise NotFound(what)
    return row


def page_of(db: Session, stmt: Select, page: int, page_size: int) -> tuple[list, int]:
    """Run a SELECT with pagination; returns (rows, total count)."""
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.execute(stmt.limit(page_size).offset((page - 1) * page_size)).all()
    return rows, total


def as_dict(result) -> dict:
    """Turn a two-column query result into {first: second} (dict(result) is wrong: Result has keys())."""
    return {row[0]: row[1] for row in result}


def student_member(db: Session, ctx: Ctx):
    """The member profile of a logged-in student (403 for non-students or students without a profile)."""
    member = db.scalar(select(Member).where(Member.user_id == ctx.user_id, Member.is_deleted.is_(False)))
    if ctx.role != "student" or member is None:
        raise HTTPException(403, "Only students with a member profile can do this")
    return member
