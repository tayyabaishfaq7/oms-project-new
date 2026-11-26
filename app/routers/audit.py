"""Role-scoped audit trail for account and workforce changes."""
import json

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.core.database import DB
from app.dependencies import CurrentUser
from app.models import AuditLog

router = APIRouter(prefix="/audit-logs", tags=["Audit"])


# GET /audit-logs - who changed what and when (filters: organization, action, entity type).
@router.get("")
def list_audit_logs(
    db: DB,
    user: CurrentUser,
    organization_id: int | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
):
    query = select(AuditLog)
    # Admin: only their own organization's audit rows. Superadmin: everything (optionally filtered). Employees: forbidden.
    if user.role == "admin":
        if organization_id is not None and organization_id != user.organization_id:
            raise HTTPException(status_code=404, detail="Audit records not found.")
        query = query.where(AuditLog.organization_id == user.organization_id)
    elif user.role == "superadmin":
        if organization_id is not None:
            query = query.where(AuditLog.organization_id == organization_id)
    else:
        raise HTTPException(status_code=403, detail="Audit logs are not available to employees.")
    if action:
        query = query.where(AuditLog.action == action)
    if entity_type:
        query = query.where(AuditLog.entity_type == entity_type)
    # Newest first, with offset/limit pagination.
    rows = db.scalars(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).offset(offset).limit(limit)).all()
    output = []
    for row in rows:
        try:
            # details are stored as JSON text; return them as real JSON when possible.
            details = json.loads(row.details) if row.details else None
        except json.JSONDecodeError:
            details = row.details
        output.append({
            "id": row.id,
            "actor_user_id": row.actor_user_id,
            "actor_name": row.actor_name,
            "actor_role": row.actor_role,
            "organization_id": row.organization_id,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "details": details,
            "created_at": row.created_at,
        })
    return output
