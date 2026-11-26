"""Organization-scoped designations. Only admins can create, update, or delete."""
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.core.database import DB
from app.dependencies import AdminUser, CurrentUser
from app.models import Department, Designation
from app.schemas import DesignationCreate, DesignationOut, DesignationUpdate

router = APIRouter(prefix="/designations", tags=["Designations"])


# Load a designation of THIS organization or answer 404.
def _get_or_404(db, des_id: int, org_id: int) -> Designation:
    des = db.get(Designation, des_id)
    if not des or des.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Designation not found")
    return des


# The department must exist in the same organization.
def _ensure_department_exists(db, department_id: int, org_id: int):
    dep = db.get(Department, department_id)
    if not dep or dep.organization_id != org_id:
        raise HTTPException(status_code=400, detail="department_id does not exist")


# Add the department name so the UI can show it directly.
def _designation_out(db: DB, designation: Designation) -> dict:
    department = db.get(Department, designation.department_id)
    return {
        "id": designation.id,
        "organization_id": designation.organization_id,
        "title": designation.title,
        "department_id": designation.department_id,
        "department_name": department.name if department else None,
        "level": designation.level,
    }


# POST /designations - admin creates a job title with a level.
@router.post("", response_model=DesignationOut, status_code=201)
def create_designation(data: DesignationCreate, db: DB, admin: AdminUser):
    _ensure_department_exists(db, data.department_id, admin.organization_id)
    des = Designation(organization_id=admin.organization_id, **data.model_dump())
    db.add(des)
    db.commit()
    db.refresh(des)
    return _designation_out(db, des)


# GET /designations - list for the organization.
@router.get("", response_model=list[DesignationOut])
def list_designations(db: DB, user: CurrentUser):
    designations = db.scalars(
        select(Designation).where(Designation.organization_id == user.organization_id).order_by(Designation.id)
    ).all()
    return [_designation_out(db, designation) for designation in designations]


# GET /designations/{id} - one designation.
@router.get("/{des_id}", response_model=DesignationOut)
def get_designation(des_id: int, db: DB, user: CurrentUser):
    return _designation_out(db, _get_or_404(db, des_id, user.organization_id))


# PUT /designations/{id} - admin edits it.
@router.put("/{des_id}", response_model=DesignationOut)
def update_designation(des_id: int, data: DesignationUpdate, db: DB, admin: AdminUser):
    des = _get_or_404(db, des_id, admin.organization_id)
    changes = data.model_dump(exclude_unset=True)
    if "department_id" in changes:
        _ensure_department_exists(db, changes["department_id"], admin.organization_id)
    for field, value in changes.items():
        setattr(des, field, value)
    db.commit()
    db.refresh(des)
    return _designation_out(db, des)


# DELETE /designations/{id} - admin deletes it.
@router.delete("/{des_id}", status_code=204)
def delete_designation(des_id: int, db: DB, admin: AdminUser):
    des = _get_or_404(db, des_id, admin.organization_id)
    db.delete(des)
    db.commit()
