"""Shared account helpers for usernames retained as legacy identifiers."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_audit
from app.core.security import hash_password
from app.models import Organization, User


# Make a unique login username from the email (or a preferred name): remove odd characters, cut to 50 chars,
# then add .1, .2, ... until nobody else has it.
def unique_username(db: Session, email: str, preferred: str | None = None) -> str:
    base = re.sub(r"[^a-zA-Z0-9._-]", ".", (preferred or email.split("@", 1)[0])).strip(".")[:50] or "employee"
    candidate = base
    suffix = 1
    while db.scalar(select(User.id).where(User.username == candidate)):
        marker = f".{suffix}"
        candidate = f"{base[:50 - len(marker)]}{marker}"
        suffix += 1
    return candidate


# Creates an organization AND its first admin account (with a temporary password) and writes the audit rows.
# It does NOT commit: the caller commits, so everything is saved together or not at all.
# Used by POST /organizations and by the superadmin AI assistant, so both follow exactly the same rules.
def create_organization_with_admin(db: Session, actor: User, *, name: str, admin_name: str, admin_email: str,
                                   temporary_password: str) -> tuple[Organization, User]:
    organization = Organization(name=name.strip(), is_active=True)
    db.add(organization)
    db.flush()                                                  # gives the organization its id
    admin = User(
        organization_id=organization.id,
        username=unique_username(db, admin_email),
        email=admin_email,
        full_name=admin_name.strip(),
        hashed_password=hash_password(temporary_password),
        role="admin",
        must_change_password=True,                              # the new admin must replace the temporary password at first sign-in
    )
    db.add(admin)
    db.flush()
    record_audit(db, actor, organization_id=organization.id, action="create", entity_type="organization",
                 entity_id=organization.id, details={"name": organization.name})
    record_audit(db, actor, organization_id=organization.id, action="create", entity_type="admin",
                 entity_id=admin.id, details={"full_name": admin.full_name, "email": admin.email})
    return organization, admin
