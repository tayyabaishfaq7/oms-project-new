"""Login rules (generic errors, rate limit) and employee registration security."""
from datetime import date

from sqlalchemy import select

from app import models


# Wrong email and wrong password give the SAME error, and the 6th failed attempt is blocked with 429.
def test_email_login_has_generic_failures_and_rate_limits(client):
    wrong_email = client.post("/auth/login", data={
        "email": "missing.account@example.com", "password": "guess",
    })
    wrong_password = client.post("/auth/login", data={
        "email": "bilal.ahmed@example.com", "password": "wrong-password",
    })
    assert wrong_email.status_code == wrong_password.status_code == 401
    assert wrong_email.json()["detail"] == wrong_password.json()["detail"] == "Invalid email or password."

    identifier = "throttle.account@example.com"
    for _ in range(5):
        response = client.post("/auth/login", data={"email": identifier, "password": "wrong"})
        assert response.status_code == 401
    assert client.post("/auth/login", data={"email": identifier, "password": "wrong"}).status_code == 429


# Self-registration only works for a pre-added employee email; the client cannot pick role or organization.
def test_employee_register_cannot_choose_role_or_organization(client, admin_headers, db):
    admin = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    position = db.scalar(select(models.Position).where(models.Position.organization_id == admin.organization_id))
    other = db.scalar(select(models.Organization).where(models.Organization.id != admin.organization_id))
    assert position and other
    roster = client.post("/employees", headers=admin_headers["ceo.nx"], json={
        "full_name": "Roster Employee",
        "email": "roster.employee@example.com",
        "position_id": position.id,
        "hire_date": date(2026, 2, 1).isoformat(),
    })
    assert roster.status_code == 201, roster.text
    registered = client.post("/auth/register", json={
        "email": "roster.employee@example.com",
        "password": "employee-password-123",
        "role": "superadmin",
        "organization_id": other.id,
    })
    assert registered.status_code == 201, registered.text
    body = registered.json()
    assert body["role"] == "employee"
    assert body["organization_id"] == admin.organization_id
    assert body["must_change_password"] is False
    assert db.get(models.Employee, roster.json()["id"]).user_id == body["id"]
