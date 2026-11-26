"""Legacy read-only cross-organization employee directory endpoint."""
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.core.database import DB
from app.dependencies import SuperAdminUser
from app.models import Employee, Organization
from app.routers.employees import _employee_out

router = APIRouter(prefix="/superadmin/data", tags=["Superadmin Data"])


# Superadmin read-only helpers used by the 'Data management' page to pick an organization.
@router.get("/organizations")
def list_organizations(db: DB, user: SuperAdminUser):
    return db.scalars(select(Organization).order_by(Organization.name)).all()


@router.get("/{resource}")
def list_resource(
    resource: str,
    db: DB,
    user: SuperAdminUser,
    organization_id: int | None = Query(default=None, gt=0),
):
    # Only the employee directory is readable here; every other resource is refused.
    if resource != "employees":
        raise HTTPException(status_code=403, detail="Superadmins have read-only access to employee data.")
    query = select(Employee).where(Employee.is_deleted.is_(False))
    if organization_id is not None:
        if not db.get(Organization, organization_id):
            raise HTTPException(status_code=404, detail="Organization not found.")
        query = query.where(Employee.organization_id == organization_id)
    return [_employee_out(db, employee) for employee in db.scalars(query.order_by(Employee.full_name, Employee.id))]


# Write attempts are always answered with 403: the superadmin can look but never change organization data.
@router.post("/{resource}", status_code=403)
def create_resource(resource: str, user: SuperAdminUser):
    raise HTTPException(status_code=403, detail="Superadmins cannot create organization data.")


@router.put("/{resource}/{record_id}", status_code=403)
def update_resource(resource: str, record_id: int, user: SuperAdminUser):
    raise HTTPException(status_code=403, detail="Superadmins cannot update organization data.")


@router.delete("/{resource}/{record_id}", status_code=403)
def delete_resource(resource: str, record_id: int, user: SuperAdminUser):
    raise HTTPException(status_code=403, detail="Superadmins cannot delete organization data.")
