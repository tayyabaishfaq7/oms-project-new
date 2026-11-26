"""Organization-scoped employee management and read-only superadmin directory."""
from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import func, select

from app.account_helpers import unique_username
from app.audit import record_audit
from app.core.database import DB
from app.core.security import hash_password
from app.dependencies import AdminUser, CurrentUser
from app.models import Department, Designation, Employee, Organization, Position, Shift, User
from app.schemas import EmployeeCreate, EmployeeOut, EmployeeSelfUpdate, EmployeeUpdate

router = APIRouter(prefix="/employees", tags=["Employees"])


# Load a non-deleted employee; when organization_id is given the employee must belong to it (tenant isolation).
def _get_or_404(db: DB, employee_id: int, organization_id: int | None = None) -> Employee:
    employee = db.get(Employee, employee_id)
    if not employee or employee.is_deleted:
        raise HTTPException(status_code=404, detail="Employee not found.")
    if organization_id is not None and employee.organization_id != organization_id:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


# Every id the client sends (department, position, designation, shift, manager) must exist INSIDE the admin's organization.
def _validate_refs(db: DB, org_id: int, *, department_id=None, position_id=None,
                   designation_id=None, shift_id=None, manager_id=None) -> None:
    checks = (
        (department_id, Department),
        (position_id, Position),
        (designation_id, Designation),
        (shift_id, Shift),
        (manager_id, Employee),
    )
    for value, model in checks:
        if value is not None:
            record = db.get(model, value)
            if not record or record.organization_id != org_id:
                raise HTTPException(status_code=400, detail=f"{model.__name__.lower()} does not exist in this organization.")


# Business rule: the department always comes from the position, and a designation must belong to that same department.
# Returns the final department id.
def _validate_department_and_position(db: DB, org_id: int, position_id: int, department_id, designation_id):
    position = db.get(Position, position_id)
    if not position or position.organization_id != org_id:
        raise HTTPException(status_code=400, detail="Position does not exist in this organization.")
    final_department = position.department_id
    if department_id is not None and department_id != final_department:
        raise HTTPException(status_code=400, detail="The selected position does not belong to the selected department.")
    if designation_id is not None:
        designation = db.get(Designation, designation_id)
        if not designation or designation.organization_id != org_id or designation.department_id != final_department:
            raise HTTPException(status_code=400, detail="The selected designation does not belong to the selected department.")
    return final_department


# Build the API view: all columns of the employee plus readable names of the related records.
def _employee_out(db: DB, employee: Employee) -> EmployeeOut:
    organization = db.get(Organization, employee.organization_id)
    department = db.get(Department, employee.department_id) if employee.department_id else None
    position = db.get(Position, employee.position_id)
    designation = db.get(Designation, employee.designation_id) if employee.designation_id else None
    manager = db.get(Employee, employee.manager_id) if employee.manager_id else None
    shift = db.get(Shift, employee.shift_id) if employee.shift_id else None
    values = {
        column.name: getattr(employee, column.name)
        for column in Employee.__table__.columns
    }
    values.update(
        organization_name=organization.name if organization else None,
        department_name=department.name if department else None,
        position_title=position.title if position else None,
        designation_title=designation.title if designation else None,
        manager_name=manager.full_name if manager else None,
        shift_name=shift.name if shift else None,
        shift_start_time=shift.start_time if shift else None,
        shift_end_time=shift.end_time if shift else None,
    )
    return EmployeeOut.model_validate(values)


# POST /employees - admin adds an employee profile (optionally with a login).
@router.post("", response_model=EmployeeOut, status_code=201)
def create_employee(data: EmployeeCreate, db: DB, admin: AdminUser):
    org_id = admin.organization_id
    email = str(data.email).strip().lower()
    if db.scalar(select(Employee.id).where(func.lower(Employee.email) == email)):
        raise HTTPException(status_code=400, detail="An employee with this email already exists.")
    # If a login with this email already exists (e.g. migrated old account) it can be linked, but only inside the same organization.
    existing_user = db.scalar(select(User).where(func.lower(User.email) == email))
    if existing_user:
        if existing_user.organization_id != org_id or existing_user.role != "employee":
            raise HTTPException(status_code=400, detail="This email already has a login account.")
        if db.scalar(select(Employee.id).where(Employee.user_id == existing_user.id)):
            raise HTTPException(status_code=400, detail="This email already has an employee profile.")
        if data.temporary_password:
            raise HTTPException(status_code=400, detail="This employee already has a login; omit the temporary password.")
    _validate_refs(db, org_id, department_id=data.department_id, position_id=data.position_id,
                   designation_id=data.designation_id, shift_id=data.shift_id, manager_id=data.manager_id)
    department_id = _validate_department_and_position(
        db, org_id, data.position_id, data.department_id, data.designation_id
    )
    # Create the profile first; a login is attached below only when needed.
    employee = Employee(
        organization_id=org_id,
        full_name=data.full_name.strip(),
        email=email,
        phone=data.phone,
        national_id=data.national_id,
        department_id=department_id,
        position_id=data.position_id,
        designation_id=data.designation_id,
        shift_id=data.shift_id,
        hire_date=data.hire_date,
        salary=data.salary,
        manager_id=data.manager_id,
        status="active",
        is_deleted=False,
    )
    db.add(employee)
    db.flush()
    if existing_user:
        existing_user.full_name = employee.full_name
        employee.user_id = existing_user.id
    # Optional: create the login at the same time with a temporary password (must be changed at first sign-in).
    elif data.temporary_password:
        account = User(
            organization_id=org_id,
            username=unique_username(db, email, data.username),
            email=email,
            full_name=employee.full_name,
            hashed_password=hash_password(data.temporary_password),
            role="employee",
            must_change_password=True,
        )
        db.add(account)
        db.flush()
        employee.user_id = account.id
    record_audit(db, admin, organization_id=org_id, action="create",
                 entity_type="employee", entity_id=employee.id,
                 details={"full_name": employee.full_name, "email": employee.email})
    db.commit()
    db.refresh(employee)
    return _employee_out(db, employee)


# GET /employees - list with filters (organization, department, status, search) and pagination; scope depends on the role.
@router.get("", response_model=list[EmployeeOut])
def list_employees(
    db: DB,
    user: CurrentUser,
    organization_id: int | None = None,
    department_id: int | None = None,
    status: str | None = None,
    search: str | None = None,
    # Pagination (offset/limit) so large organizations do not return thousands of rows at once.
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
):
    # Who sees what: superadmin = everyone (optionally one organization), admin = own organization, employee = only themselves.
    query = select(Employee)
    if user.role == "superadmin":
        if organization_id is not None:
            query = query.where(Employee.organization_id == organization_id)
    elif user.role == "admin":
        query = query.where(Employee.organization_id == user.organization_id)
    else:
        query = query.where(
            Employee.organization_id == user.organization_id,
            Employee.user_id == user.id,
            Employee.is_deleted.is_(False),
        )
    if department_id is not None:
        query = query.where(Employee.department_id == department_id)
    if status:
        query = query.where(Employee.status == status)
    if search:
        needle = f"%{search.strip()}%"
        query = query.where((Employee.full_name.ilike(needle)) | (Employee.email.ilike(needle)))
    employees = db.scalars(query.order_by(Employee.full_name, Employee.id).offset(offset).limit(limit)).all()
    return [_employee_out(db, employee) for employee in employees]


# GET /employees/{id} - one employee (an employee may only open their own).
@router.get("/{employee_id}", response_model=EmployeeOut)
def get_employee(employee_id: int, db: DB, user: CurrentUser):
    employee = _get_or_404(db, employee_id, user.organization_id if user.role != "superadmin" else None)
    if user.role == "employee" and employee.user_id != user.id:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return _employee_out(db, employee)


# PUT /employees/{id} - admin edits an employee; keeps the linked login in sync and writes an audit row.
@router.put("/{employee_id}", response_model=EmployeeOut)
def update_employee(employee_id: int, data: EmployeeUpdate, db: DB, user: CurrentUser):
    # Only organization admins may edit employees (the superadmin is read-only here).
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only organization admins can update employees.")
    employee = _get_or_404(db, employee_id, user.organization_id)
    changes = data.model_dump(exclude_unset=True)
    email = str(changes["email"]).strip().lower() if "email" in changes else None
    if email and email != employee.email.lower():
        if db.scalar(select(Employee.id).where(func.lower(Employee.email) == email, Employee.id != employee.id)):
            raise HTTPException(status_code=400, detail="An employee with this email already exists.")
        if db.scalar(select(User.id).where(func.lower(User.email) == email, User.id != employee.user_id)):
            raise HTTPException(status_code=400, detail="This email already has a login account.")
        changes["email"] = email
    _validate_refs(
        db, user.organization_id,
        department_id=changes.get("department_id", employee.department_id),
        position_id=changes.get("position_id", employee.position_id),
        designation_id=changes.get("designation_id", employee.designation_id),
        shift_id=changes.get("shift_id", employee.shift_id),
        manager_id=changes.get("manager_id", employee.manager_id),
    )
    position_id = changes.get("position_id", employee.position_id)
    department_id = changes.get("department_id", employee.department_id)
    # Moving to another position moves the department too: ignore the old department so it is recalculated from the new position.
    if "position_id" in changes and "department_id" not in changes:
        department_id = None
    changes["department_id"] = _validate_department_and_position(
        db, user.organization_id, position_id, department_id,
        changes.get("designation_id", employee.designation_id),
    )
    if changes.get("manager_id") == employee.id:
        raise HTTPException(status_code=400, detail="An employee cannot be their own manager.")
    # Remember the old values for the audit log.
    before = {key: getattr(employee, key) for key in changes}
    for key, value in changes.items():
        setattr(employee, key, value)
    if "full_name" in changes and employee.user_id:
        account = db.get(User, employee.user_id)
        if account:
            account.full_name = employee.full_name
    if "email" in changes and employee.user_id:
        account = db.get(User, employee.user_id)
        if account:
            account.email = employee.email
    # Keep the login in sync with the employment status: resigned/terminated -> login disabled, active again -> enabled.
    if employee.status != "active" and employee.user_id:
        account = db.get(User, employee.user_id)
        if account:
            account.is_active = False
    elif "status" in changes and employee.status == "active" and employee.user_id:
        account = db.get(User, employee.user_id)
        if account:
            account.is_active = True
    record_audit(db, user, organization_id=user.organization_id, action="update",
                 entity_type="employee", entity_id=employee.id,
                 details={"before": before, "after": changes})
    db.commit()
    db.refresh(employee)
    return _employee_out(db, employee)


# POST /employees/{id}/reactivate - bring back a resigned / soft-deleted employee and re-enable the login.
@router.post("/{employee_id}/reactivate", response_model=EmployeeOut)
def reactivate_employee(employee_id: int, db: DB, admin: AdminUser):
    employee = db.get(Employee, employee_id)
    if not employee or employee.organization_id != admin.organization_id:
        raise HTTPException(status_code=404, detail="Employee not found.")
    employee.is_deleted = False
    employee.status = "active"
    if employee.user_id:
        account = db.get(User, employee.user_id)
        if account:
            account.is_active = True
    record_audit(db, admin, organization_id=admin.organization_id, action="reactivate",
                 entity_type="employee", entity_id=employee.id,
                 details={"email": employee.email})
    db.commit()
    db.refresh(employee)
    return _employee_out(db, employee)


# DELETE /employees/{id} - soft delete (marks resigned, disables the login, keeps all history).
@router.delete("/{employee_id}", status_code=204)
def delete_employee(employee_id: int, db: DB, admin: AdminUser):
    employee = _get_or_404(db, employee_id, admin.organization_id)
    # Soft delete: history (attendance, leave, audit) is preserved; the login is disabled below.
    employee.is_deleted = True
    employee.status = "resigned"
    if employee.user_id:
        account = db.get(User, employee.user_id)
        if account:
            account.is_active = False
    record_audit(db, admin, organization_id=admin.organization_id, action="deactivate",
                 entity_type="employee", entity_id=employee.id,
                 details={"email": employee.email, "reason": "soft_delete"})
    db.commit()
    return Response(status_code=204)
