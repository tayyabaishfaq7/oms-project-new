"""Role rules for organization data: superadmin is read-only, admins are scoped to their organization, soft delete keeps history."""
from datetime import date

from sqlalchemy import func, select

from app import models


# Superadmin creates an organization + its admin; the admin must change the temporary password.
def test_superadmin_can_create_organization_and_temporary_admin(client, super_headers, db):
    response = client.post("/organizations", headers=super_headers, json={
        "name": "RBAC test organization",
        "admin_name": "Test Admin",
        "admin_email": "tenant.admin@example.com",
        "temporary_password": "temporary-password-123",
    })
    assert response.status_code == 201, response.text
    organization = response.json()
    assert organization["admin_name"] == "Test Admin"
    assert organization["employee_count"] == 0
    user = db.scalar(select(models.User).where(models.User.email == "tenant.admin@example.com"))
    assert user and user.role == "admin" and user.must_change_password


# Superadmin gets 403 on every write to employee, attendance and shift data.
def test_superadmin_is_forbidden_from_employee_attendance_and_shift_writes(client, super_headers, db):
    employee = db.scalar(select(models.Employee))
    assert employee
    payload = {
        "full_name": "Forbidden Employee",
        "email": "forbidden.employee@example.test",
        "position_id": employee.position_id,
        "hire_date": date(2026, 1, 1).isoformat(),
    }
    assert client.post("/employees", headers=super_headers, json=payload).status_code == 403
    assert client.put(f"/employees/{employee.id}", headers=super_headers, json={"full_name": "No"}).status_code == 403
    assert client.delete(f"/employees/{employee.id}", headers=super_headers).status_code == 403
    assert client.post("/attendance", headers=super_headers, json={
        "employee_id": employee.id, "date": "2098-01-01", "status": "present",
    }).status_code == 403
    assert client.post("/shifts", headers=super_headers, json={
        "name": "Forbidden shift", "start_time": "08:00", "end_time": "16:00",
    }).status_code == 403
    assert client.get("/superadmin/data/employees", headers=super_headers).status_code == 200
    assert client.post("/superadmin/data/employees?organization_id=1", headers=super_headers, json=payload).status_code == 403


# Admin can create/update/delete only inside their organization; deleting keeps the history.
def test_admin_employee_crud_is_scoped_and_soft_delete_keeps_history(client, admin_headers, db):
    admin = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    own_position = db.scalar(select(models.Position).where(
        models.Position.organization_id == admin.organization_id,
        models.Position.department_id.is_not(None),
    ))
    other_employee = db.scalar(select(models.Employee).where(models.Employee.organization_id != admin.organization_id))
    assert own_position and other_employee
    headers = admin_headers["ceo.nx"]
    created = client.post("/employees", headers=headers, json={
        "full_name": "New Tenant Employee",
        "email": "new.tenant.employee@example.com",
        "position_id": own_position.id,
        "hire_date": date(2026, 1, 1).isoformat(),
    })
    assert created.status_code == 201, created.text
    employee_id = created.json()["id"]
    assert created.json()["organization_name"] == db.get(models.Organization, admin.organization_id).name
    assert created.json()["position_title"] == own_position.title
    assert client.get(f"/employees/{other_employee.id}", headers=headers).status_code == 404
    assert client.put(f"/employees/{other_employee.id}", headers=headers, json={"full_name": "Foreign"}).status_code == 404

    update = client.put(f"/employees/{employee_id}", headers=headers, json={"full_name": "Updated Tenant Employee"})
    assert update.status_code == 200, update.text
    assert update.json()["full_name"] == "Updated Tenant Employee"
    before = db.scalar(select(func.count(models.Employee.id)).where(models.Employee.id == employee_id))
    assert before == 1
    assert client.delete(f"/employees/{employee_id}", headers=headers).status_code == 204
    assert db.get(models.Employee, employee_id) is not None
    assert db.get(models.Employee, employee_id).is_deleted
    listed = client.get("/employees", headers=headers)
    assert listed.status_code == 200
    assert any(row["id"] == employee_id and row["is_deleted"] for row in listed.json())
    assert client.get(f"/employees/{employee_id}", headers=headers).status_code == 404
    assert client.post(f"/employees/{employee_id}/reactivate", headers=headers).status_code == 200


# Adding a profile for an email that already has a (migrated) login links them and keeps the password.
def test_admin_can_link_migrated_employee_account_to_profile(client, admin_headers, db):
    admin = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    position = db.scalar(select(models.Position).where(
        models.Position.organization_id == admin.organization_id,
        models.Position.department_id.is_not(None),
    ))
    legacy_account = models.User(
        organization_id=admin.organization_id,
        username="legacy.hr.account",
        email="migrated.hr.account@example.com",
        full_name=None,
        hashed_password="existing-password-hash",
        role="employee",
    )
    db.add(legacy_account)
    db.commit()

    response = client.post("/employees", headers=admin_headers["ceo.nx"], json={
        "full_name": "Migrated Employee",
        "email": legacy_account.email,
        "position_id": position.id,
        "hire_date": date(2020, 1, 1).isoformat(),
    })
    assert response.status_code == 201, response.text
    assert response.json()["user_id"] == legacy_account.id
    db.expire_all()
    assert db.get(models.User, legacy_account.id).role == "employee"
    assert db.get(models.User, legacy_account.id).full_name == "Migrated Employee"


# Changes are written to the audit log and each admin only sees their own organization's audit rows.
def test_admin_writes_audit_and_sees_only_own_organization(client, admin_headers, db):
    admin = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    employee = db.scalar(select(models.Employee).where(models.Employee.organization_id == admin.organization_id))
    response = client.put(f"/employees/{employee.id}", headers=admin_headers["ceo.nx"], json={"phone": "555-0100"})
    assert response.status_code == 200, response.text
    logs = client.get("/audit-logs", headers=admin_headers["ceo.nx"])
    assert logs.status_code == 200
    assert logs.json()
    assert {row["organization_id"] for row in logs.json()} == {admin.organization_id}
    assert any(row["entity_type"] == "employee" for row in logs.json())
    assert client.get(f"/audit-logs?organization_id={admin.organization_id + 10000}", headers=admin_headers["ceo.nx"]).status_code == 404


# An employee can open only their own profile.
def test_employee_reads_only_own_profile(client, db):
    user = db.scalar(select(models.User).where(models.User.username == "bilal.ahmed"))
    login = client.post("/auth/login", data={"email": user.email, "password": "employee123"})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    response = client.get("/employees", headers=headers)
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["user_id"] == user.id
    other = db.scalar(select(models.Employee).where(models.Employee.user_id != user.id))
    assert client.get(f"/employees/{other.id}", headers=headers).status_code == 404


# Manual attendance can only be created for employees of the admin's organization.
def test_admin_can_create_attendance_only_for_employees_in_own_organization(client, admin_headers, db):
    own_admin = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    own_employee = db.scalar(select(models.Employee).where(models.Employee.organization_id == own_admin.organization_id))
    other_employee = db.scalar(select(models.Employee).where(models.Employee.organization_id != own_admin.organization_id))
    assert own_employee and other_employee
    headers = admin_headers["ceo.nx"]
    entry = {"employee_id": own_employee.id, "date": date(2098, 1, 2).isoformat(), "status": "present"}
    created = client.post("/attendance", headers=headers, json=entry)
    assert created.status_code == 201, created.text
    assert created.json()["organization_id"] == own_admin.organization_id
    assert created.json()["employee_name"] == own_employee.full_name
    assert client.post("/attendance", headers=headers, json=entry).status_code == 400
    cross_org = client.post("/attendance", headers=headers, json={
        **entry, "employee_id": other_employee.id, "date": date(2098, 1, 3).isoformat(),
    })
    assert cross_org.status_code == 400
