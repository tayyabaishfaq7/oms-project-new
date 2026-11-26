"""Organization-scoped shifts. Only admins can create, update, or delete."""
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.core.database import DB
from app.dependencies import AdminUser, CurrentEmployee, CurrentUser
from app.models import Employee, Shift
from app.schemas import ShiftCreate, ShiftOut, ShiftUpdate

router = APIRouter(prefix="/shifts", tags=["Shifts"])


# Load a shift of THIS organization or answer 404.
def _get_or_404(db, shift_id: int, org_id: int) -> Shift:
    shift = db.get(Shift, shift_id)
    if not shift or shift.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Shift not found")
    return shift


# POST /shifts - admin creates a shift (name + start/end time).
@router.post("", response_model=ShiftOut, status_code=201)
def create_shift(data: ShiftCreate, db: DB, admin: AdminUser):
    shift = Shift(organization_id=admin.organization_id, **data.model_dump())
    db.add(shift)
    db.commit()
    db.refresh(shift)
    return shift


# GET /shifts - admin: all shifts of the organization; employee: only their own shift.
@router.get("", response_model=list[ShiftOut])
def list_shifts(db: DB, user: CurrentUser):
    # An employee only sees their own shift.
    if user.role == "employee":
        employee = db.scalar(select(Employee).where(Employee.user_id == user.id, Employee.is_deleted.is_(False)))
        if not employee or not employee.shift_id:
            return []
        return db.scalars(select(Shift).where(Shift.id == employee.shift_id, Shift.organization_id == user.organization_id)).all()
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only organization members can view shifts.")
    return db.scalars(
        select(Shift).where(Shift.organization_id == user.organization_id).order_by(Shift.id)
    ).all()


# GET /shifts/{id} - one shift.
@router.get("/{shift_id}", response_model=ShiftOut)
def get_shift(shift_id: int, db: DB, user: CurrentUser):
    return _get_or_404(db, shift_id, user.organization_id)


# PUT /shifts/{id} - admin edits a shift.
@router.put("/{shift_id}", response_model=ShiftOut)
def update_shift(shift_id: int, data: ShiftUpdate, db: DB, admin: AdminUser):
    shift = _get_or_404(db, shift_id, admin.organization_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(shift, field, value)
    db.commit()
    db.refresh(shift)
    return shift


# DELETE /shifts/{id} - admin deletes a shift.
@router.delete("/{shift_id}", status_code=204)
def delete_shift(shift_id: int, db: DB, admin: AdminUser):
    shift = _get_or_404(db, shift_id, admin.organization_id)
    db.delete(shift)
    db.commit()
