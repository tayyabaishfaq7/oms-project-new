"""Organization admin management of employee login accounts only."""
from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import func, select

from app.account_helpers import unique_username
from app.audit import record_audit
from app.core.database import DB
from app.core.security import hash_password
from app.dependencies import AdminUser
from app.models import Employee, User
from app.schemas import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["Users"])


# Load an employee login of THIS organization only; anything else looks like 'not found' (no information leak).
def _get_or_404(db: DB, user_id: int, organization_id: int) -> User:
    user = db.get(User, user_id)
    if not user or user.organization_id != organization_id or user.role != "employee":
        raise HTTPException(status_code=404, detail="User not found.")
    return user


# POST /users - admin creates a login for an existing employee profile.
@router.post("", response_model=UserOut, status_code=201)
def create_user(data: UserCreate, db: DB, admin: AdminUser):
    email = str(data.email).strip().lower()
    # A login can only be created for an existing, active employee profile that has no login yet.
    employee = db.scalar(select(Employee).where(
        Employee.organization_id == admin.organization_id,
        func.lower(Employee.email) == email,
        Employee.user_id.is_(None),
        Employee.status == "active",
        Employee.is_deleted.is_(False),
    ))
    if not employee:
        raise HTTPException(status_code=404, detail="Active employee record not found for this email.")
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise HTTPException(status_code=400, detail="This email is already registered.")
    user = User(
        organization_id=admin.organization_id,
        username=unique_username(db, email, data.username),
        email=email,
        full_name=employee.full_name,
        hashed_password=hash_password(data.password),
        role="employee",
        # The admin sets a temporary password, so the employee must change it at first sign-in.
        must_change_password=True,
    )
    db.add(user)
    db.flush()
    # Link the new login to the employee profile.
    employee.user_id = user.id
    record_audit(db, admin, organization_id=admin.organization_id, action="create",
                 entity_type="employee_login", entity_id=user.id,
                 details={"employee_id": employee.id, "email": email})
    db.commit()
    db.refresh(user)
    return user


# GET /users - admin lists the employee logins of their own organization.
@router.get("", response_model=list[UserOut])
def list_users(db: DB, admin: AdminUser):
    return db.scalars(
        select(User).where(User.organization_id == admin.organization_id, User.role == "employee").order_by(User.id)
    ).all()


# GET /users/{id} - one employee login.
@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: int, db: DB, admin: AdminUser):
    return _get_or_404(db, user_id, admin.organization_id)


# PUT /users/{id} - change email or active flag.
@router.put("/{user_id}", response_model=UserOut)
def update_user(user_id: int, data: UserUpdate, db: DB, admin: AdminUser):
    user = _get_or_404(db, user_id, admin.organization_id)
    changes = data.model_dump(exclude_unset=True)
    # Changing the email also updates the linked employee profile so both stay in sync.
    if "email" in changes:
        email = str(changes["email"]).strip().lower()
        duplicate = db.scalar(select(User.id).where(
            func.lower(User.email) == email,
            User.id != user.id,
        ))
        if duplicate:
            raise HTTPException(status_code=400, detail="This email is already registered.")
        employee = db.scalar(select(Employee).where(Employee.user_id == user.id))
        if employee:
            employee.email = email
        user.email = email
    if "is_active" in changes:
        user.is_active = changes["is_active"]
    record_audit(db, admin, organization_id=admin.organization_id, action="update",
                 entity_type="employee_login", entity_id=user.id,
                 details={"fields": sorted(changes)})
    db.commit()
    db.refresh(user)
    return user


# DELETE /users/{id} - deactivates the login (soft delete).
@router.delete("/{user_id}", status_code=204)
def deactivate_user(user_id: int, db: DB, admin: AdminUser):
    user = _get_or_404(db, user_id, admin.organization_id)
    # Deactivation instead of deletion: the account and its history are kept, the person just cannot log in.
    user.is_active = False
    record_audit(db, admin, organization_id=admin.organization_id, action="deactivate",
                 entity_type="employee_login", entity_id=user.id, details={"email": user.email})
    db.commit()
    return Response(status_code=204)
