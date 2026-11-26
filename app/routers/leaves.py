"""
Leave requests. Employees apply and view their own; organization admins review their tenant's requests.
"""
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.core.database import DB
from app.dependencies import AdminUser, CurrentEmployee, CurrentUser
from app.models import Employee, LeaveRequest, Organization
from app.schemas import LeaveCreate, LeaveOut

router = APIRouter(prefix="/leaves", tags=["Leave Requests"])


# Load a leave request of THIS organization or answer 404.
def _get_or_404(db, leave_id: int, org_id: int) -> LeaveRequest:
    leave = db.get(LeaveRequest, leave_id)
    if not leave or leave.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Leave request not found")
    return leave


# Build the API view with employee and organization names.
def _leave_out(db, leave: LeaveRequest) -> dict:
    employee = db.get(Employee, leave.employee_id)
    organization = db.get(Organization, leave.organization_id)
    return {
        "id": leave.id,
        "organization_id": leave.organization_id,
        "employee_id": leave.employee_id,
        "leave_type": leave.leave_type,
        "start_date": leave.start_date,
        "end_date": leave.end_date,
        "reason": leave.reason,
        "status": leave.status,
        "approved_by": leave.approved_by,
        "employee_name": employee.full_name if employee else None,
        "organization_name": organization.name if organization else None,
    }


# POST /leaves - employee applies for leave.
@router.post("", response_model=LeaveOut, status_code=201)
def apply_leave(data: LeaveCreate, db: DB, employee: CurrentEmployee):
    if employee.status != "active":
        raise HTTPException(status_code=403, detail="Only active employees can request leave.")
    if data.end_date < data.start_date:
        raise HTTPException(status_code=400, detail="end_date cannot be before start_date")
    # Rule: an employee cannot have two pending/approved leaves that overlap in dates.
    overlap = db.scalar(select(LeaveRequest.id).where(
        LeaveRequest.employee_id == employee.id, LeaveRequest.status.in_(["pending", "approved"]),
        LeaveRequest.start_date <= data.end_date, LeaveRequest.end_date >= data.start_date))
    if overlap:
        raise HTTPException(status_code=400, detail="You already have a pending/approved leave in these dates")
    # New requests always start as 'pending'.
    leave = LeaveRequest(
        organization_id=employee.organization_id, employee_id=employee.id,
        status="pending", **data.model_dump(),
    )
    db.add(leave)
    db.commit()
    db.refresh(leave)
    return _leave_out(db, leave)


# GET /leaves - employee: own requests; admin: all requests of the organization.
@router.get("", response_model=list[LeaveOut])
def list_leaves(db: DB, user: CurrentUser):
    if user.role not in ("admin", "employee"):
        raise HTTPException(status_code=403, detail="Superadmins cannot view leave requests.")
    query = (
        select(LeaveRequest)
        .where(LeaveRequest.organization_id == user.organization_id)
        .order_by(LeaveRequest.id.desc())
    )
    if user.role == "employee":
        own = db.scalar(select(Employee).where(Employee.user_id == user.id))
        if not own:
            return []
        query = query.where(LeaveRequest.employee_id == own.id)
    return [_leave_out(db, leave) for leave in db.scalars(query).all()]


# PUT /leaves/{id}/approve - admin approves a pending request.
@router.put("/{leave_id}/approve", response_model=LeaveOut)
def approve_leave(leave_id: int, db: DB, admin: AdminUser):
    leave = _get_or_404(db, leave_id, admin.organization_id)
    if leave.status != "pending":
        raise HTTPException(status_code=400, detail=f"Leave is already {leave.status}")
    leave.status = "approved"
    # Remember which admin reviewed the request.
    leave.approved_by = admin.id
    db.commit()
    db.refresh(leave)
    return _leave_out(db, leave)


# PUT /leaves/{id}/reject - admin rejects a pending request.
@router.put("/{leave_id}/reject", response_model=LeaveOut)
def reject_leave(leave_id: int, db: DB, admin: AdminUser):
    leave = _get_or_404(db, leave_id, admin.organization_id)
    if leave.status != "pending":
        raise HTTPException(status_code=400, detail=f"Leave is already {leave.status}")
    leave.status = "rejected"
    leave.approved_by = admin.id
    db.commit()
    db.refresh(leave)
    return _leave_out(db, leave)
