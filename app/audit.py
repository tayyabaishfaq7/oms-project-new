"""Helpers for recording sensitive changes in the same transaction as the change."""
import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models import AuditLog, User


# Add one row to audit_logs (who did what to which record). It does NOT commit: the caller commits,
# so the audit row and the change itself are saved in the same transaction.
def record_audit(
    db: Session,
    actor: User,
    *,
    organization_id: Optional[int],
    action: str,
    entity_type: str,
    entity_id: int,
    details: Optional[dict[str, Any]] = None,
) -> None:
    # details is stored as compact JSON text (before/after values, email, etc.).
    db.add(AuditLog(
        actor_user_id=actor.id,
        actor_name=actor.full_name or actor.username,
        actor_role=actor.role,
        organization_id=organization_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=json.dumps(details, default=str, separators=(",", ":")) if details else None,
    ))
