"""Audit trail helper: one function that records who did what (added to the caller's transaction)."""
import json

from sqlalchemy.orm import Session

from lms.models import AuditLog


def audit(db: Session, *, library_id: int | None, user_id: int | None, action: str, entity: str,
          entity_id: int | None = None, detail: dict | str | None = None) -> None:
    """Add an audit row to the current transaction (committed together with the change it describes)."""
    text = json.dumps(detail, ensure_ascii=False, default=str) if isinstance(detail, dict) else detail
    db.add(AuditLog(library_id=library_id, user_id=user_id, action=action, entity=entity, entity_id=entity_id,
                    detail=text))
