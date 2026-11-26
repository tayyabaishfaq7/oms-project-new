"""Shared account helpers for usernames retained as legacy identifiers."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User


def unique_username(db: Session, email: str, preferred: str | None = None) -> str:
    base = re.sub(r"[^a-zA-Z0-9._-]", ".", (preferred or email.split("@", 1)[0])).strip(".")[:50] or "employee"
    candidate = base
    suffix = 1
    while db.scalar(select(User.id).where(User.username == candidate)):
        marker = f".{suffix}"
        candidate = f"{base[:50 - len(marker)]}{marker}"
        suffix += 1
    return candidate
