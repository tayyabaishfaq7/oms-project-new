"""Superadmin organization/admin management and read-only tenant identity endpoints."""
from datetime import datetime, time

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import func, select

from app.account_helpers import create_organization_with_admin, unique_username
from app.audit import record_audit
from app.core.config import TIMEZONE
from app.core.database import DB
from app.core.security import hash_password
from app.dependencies import CurrentUser, SuperAdminUser
from app.models import Attendance, AuditLog, Employee, LeaveRequest, Organization, User
from app.schemas import AdminAccountCreate, OrganizationCreate, OrganizationOut, OrganizationUpdate, UserOut
from zoneinfo import ZoneInfo

router = APIRouter(prefix="/organizations", tags=["Organizations"])
LOCAL_TZ = ZoneInfo(TIMEZONE)


# Helper: load an organization or answer 404.
def _organization_or_404(db: DB, organization_id: int) -> Organization:
    organization = db.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return organization


# Helper: the currently active admin account of an organization (None if there is none).
def _active_admin(db: DB, organization_id: int):
    return db.scalar(select(User).where(
        User.organization_id == organization_id,
        User.role == "admin",
        User.is_active.is_(True),
    ).order_by(User.id))


# Helper: best available display name for an admin.
def _admin_name(db: DB, admin: User | None) -> str | None:
    if admin is None:
        return None
    if admin.full_name:
        return admin.full_name
    employee = db.scalar(select(Employee).where(Employee.user_id == admin.id))
    return employee.full_name if employee else admin.username


# Helper: build the API view of an organization (adds admin name/email and employee count).
def _organization_out(db: DB, organization: Organization) -> dict:
    admin = _active_admin(db, organization.id)
    count = db.scalar(select(func.count(Employee.id)).where(
        Employee.organization_id == organization.id,
        Employee.is_deleted.is_(False),
    )) or 0
    return {
        "id": organization.id,
        "name": organization.name,
        "is_active": organization.is_active,
        "admin_name": _admin_name(db, admin),
        "admin_email": admin.email if admin else None,
        "employee_count": count,
    }


# POST /organizations - superadmin creates an organization together with its first admin.
@router.post("", response_model=OrganizationOut, status_code=201)
def create_organization(data: OrganizationCreate, db: DB, actor: SuperAdminUser):
    if db.scalar(select(Organization.id).where(func.lower(Organization.name) == data.name.strip().lower())):
        raise HTTPException(status_code=400, detail="Organization name already exists.")
    email = str(data.admin_email).strip().lower()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise HTTPException(status_code=400, detail="This email is already registered.")

    # Creating an organization and its first admin happens in ONE transaction (shared helper, see app/account_helpers.py).
    organization, _admin = create_organization_with_admin(
        db, actor, name=data.name, admin_name=data.admin_name, admin_email=email, temporary_password=data.temporary_password)
    db.commit()
    db.refresh(organization)
    return _organization_out(db, organization)


# GET /organizations - superadmin lists all organizations.
@router.get("", response_model=list[OrganizationOut])
def list_organizations(db: DB, actor: SuperAdminUser):
    organizations = db.scalars(select(Organization).order_by(Organization.name, Organization.id)).all()
    return [_organization_out(db, organization) for organization in organizations]


# GET /organizations/me - the signed-in user's own organization (used on the Account page).
@router.get("/me", response_model=OrganizationOut)
def my_organization(db: DB, user: CurrentUser):
    if user.organization_id is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    organization = _organization_or_404(db, user.organization_id)
    return _organization_out(db, organization)


# PUT /organizations/me - always 403: only the superadmin may update organizations.
@router.put("/me", response_model=OrganizationOut)
def update_my_organization(user: CurrentUser):
    raise HTTPException(status_code=403, detail="Only a superadmin can update organizations.")


# GET /organizations/{id} - superadmin: organization detail with today's headcount/attendance numbers.
@router.get("/{organization_id}")
def organization_detail(organization_id: int, db: DB, actor: SuperAdminUser):
    organization = _organization_or_404(db, organization_id)
    # Dashboard-style numbers for one organization (superadmin read-only view).
    today = datetime.now(LOCAL_TZ).date()
    admin = _active_admin(db, organization.id)
    employees = db.scalar(select(func.count(Employee.id)).where(
        Employee.organization_id == organization.id, Employee.is_deleted.is_(False),
    )) or 0
    active = db.scalar(select(func.count(Employee.id)).where(
        Employee.organization_id == organization.id, Employee.is_deleted.is_(False), Employee.status == "active",
    )) or 0
    resigned = db.scalar(select(func.count(Employee.id)).where(
        Employee.organization_id == organization.id, Employee.is_deleted.is_(False), Employee.status == "resigned",
    )) or 0
    present_today = db.scalar(select(func.count(Attendance.id)).where(
        Attendance.organization_id == organization.id, Attendance.date == today, Attendance.status == "present",
    )) or 0
    late_today = db.scalar(select(func.count(Attendance.id)).where(
        Attendance.organization_id == organization.id, Attendance.date == today, Attendance.status == "late",
    )) or 0
    pending_leaves = db.scalar(select(func.count(LeaveRequest.id)).where(
        LeaveRequest.organization_id == organization.id, LeaveRequest.status == "pending",
    )) or 0
    return {
        **_organization_out(db, organization),
        "admin_name": _admin_name(db, admin),
        "admin_email": admin.email if admin else None,
        "metrics": {
            "employees": employees,
            "active_employees": active,
            "present_today": present_today,
            "late_today": late_today,
            "pending_leaves": pending_leaves,
            "resigned": resigned,
        },
    }


# PUT /organizations/{id} - superadmin: rename or activate/deactivate (deactivation blocks every login of that organization).
@router.put("/{organization_id}", response_model=OrganizationOut)
def update_organization(organization_id: int, data: OrganizationUpdate, db: DB, actor: SuperAdminUser):
    organization = _organization_or_404(db, organization_id)
    changes = data.model_dump(exclude_unset=True)
    if "name" in changes:
        name = changes["name"].strip()
        duplicate = db.scalar(select(Organization.id).where(
            func.lower(Organization.name) == name.lower(),
            Organization.id != organization.id,
        ))
        if duplicate:
            raise HTTPException(status_code=400, detail="Organization name already exists.")
        changes["name"] = name
    # Remember old values so the audit log can show before/after.
    before = {field: getattr(organization, field) for field in changes}
    for field, value in changes.items():
        setattr(organization, field, value)
    # Switching is_active from true to false is logged as 'deactivate', everything else as 'update'.
    action = "deactivate" if before.get("is_active") is True and changes.get("is_active") is False else "update"
    record_audit(db, actor, organization_id=organization.id, action=action,
                 entity_type="organization", entity_id=organization.id,
                 details={"before": before, "after": changes})
    db.commit()
    db.refresh(organization)
    return _organization_out(db, organization)


# POST /organizations/{id}/admins - superadmin: create (or replace) the organization's admin account.
@router.post("/{organization_id}/admins", response_model=UserOut, status_code=201)
def create_or_replace_admin(
    organization_id: int, data: AdminAccountCreate, db: DB, actor: SuperAdminUser,
):
    organization = _organization_or_404(db, organization_id)
    email = str(data.email).strip().lower()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise HTTPException(status_code=400, detail="This email is already registered.")
    # Each organization has one active admin. Replacing needs replace_existing=true, then the old admins are deactivated.
    existing = db.scalars(select(User).where(
        User.organization_id == organization.id,
        User.role == "admin",
        User.is_active.is_(True),
    )).all()
    if existing and not data.replace_existing:
        raise HTTPException(status_code=409, detail="An active admin already exists. Confirm replacement to continue.")
    # Deactivate (not delete) the old admin(s) and audit it.
    for old_admin in existing:
        old_admin.is_active = False
        record_audit(db, actor, organization_id=organization.id, action="deactivate",
                     entity_type="admin", entity_id=old_admin.id,
                     details={"email": old_admin.email, "reason": "replaced"})

    admin = User(
        organization_id=organization.id,
        username=unique_username(db, email),
        email=email,
        full_name=data.full_name.strip(),
        hashed_password=hash_password(data.temporary_password),
        role="admin",
        must_change_password=True,
    )
    db.add(admin)
    db.flush()
    record_audit(db, actor, organization_id=organization.id, action="create",
                 entity_type="admin", entity_id=admin.id,
                 details={"full_name": admin.full_name, "email": admin.email})
    db.commit()
    db.refresh(admin)
    return admin


# DELETE /organizations/{id}/admins - superadmin: deactivate the organization's admin(s).
@router.delete("/{organization_id}/admins", status_code=204)
def deactivate_admin(organization_id: int, db: DB, actor: SuperAdminUser):
    organization = _organization_or_404(db, organization_id)
    admins = db.scalars(select(User).where(
        User.organization_id == organization.id,
        User.role == "admin",
        User.is_active.is_(True),
    )).all()
    if not admins:
        raise HTTPException(status_code=404, detail="Active organization admin not found.")
    # Deactivate every active admin of this organization (the organization then cannot be managed until a new admin is assigned).
    for admin in admins:
        admin.is_active = False
        record_audit(db, actor, organization_id=organization.id, action="deactivate",
                     entity_type="admin", entity_id=admin.id, details={"email": admin.email})
    db.commit()
    return Response(status_code=204)
