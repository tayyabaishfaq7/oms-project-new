"""Dashboard summaries per role, redirects / static frontend, and agent-log access rules."""
import re

import pytest
from sqlalchemy import select

from app import models


# Superadmin dashboard shows totals across all 5 organizations.
def test_superadmin_dashboard_is_global(client, super_headers):
    response = client.get("/dashboard/summary", headers=super_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scope"] == "all"
    assert body["metrics"]["organizations"] == 5
    assert len(body["organizations"]) == 5
    assert body["metrics"]["employees"] == sum(org["employees"] for org in body["organizations"])


# / and /chat redirect to /app/, while /docs still works.
def test_root_and_legacy_chat_redirect_to_static_app_without_hiding_api_docs(client):
    root = client.get("/", follow_redirects=False)
    chat = client.get("/chat", follow_redirects=False)

    assert root.status_code == 307
    assert root.headers["location"] == "/app/"
    assert chat.status_code == 307
    assert chat.headers["location"] == "/app/"
    assert client.get("/docs").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}


# If the frontend was built (npm run build) it is served at /app/; skipped otherwise.
def test_app_staticfiles_serves_vite_build(client):
    from app.main import _frontend_directory

    if _frontend_directory() is None:
        pytest.skip("Run `npm run build` in frontend before testing the bundled static app.")

    response = client.get("/app/")
    assert response.status_code == 200, response.text
    assert "text/html" in response.headers["content-type"]
    assert '<div id="root">' in response.text
    assert "/app/assets/" in response.text
    assets = re.findall(r'(?:src|href)="(/app/assets/[^"]+)"', response.text)
    assert assets
    for asset in assets:
        assert client.get(asset).status_code == 200


# An admin's dashboard only counts their own organization.
def test_organization_dashboard_is_tenant_scoped(client, admin_headers, db):
    user = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    response = client.get("/dashboard/summary", headers=admin_headers["ceo.nx"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scope"] == "organization"
    assert body["organization"] == db.get(models.Organization, user.organization_id).name
    assert body["metrics"]["employees"] == len(client.get("/employees", headers=admin_headers["ceo.nx"]).json())
    assert "organizations" not in body
    assert body["headcount_by_department"]


# An employee's dashboard contains only their own numbers.
def test_employee_dashboard_only_returns_own_summary(client):
    login = client.post("/auth/login", data={"username": "bilal.ahmed", "password": "employee123"})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = client.get("/dashboard/summary", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scope"] == "employee"
    assert body["employee"]["email"]
    assert "organizations" not in body
    assert body["metrics"]["pending_leaves"] >= 0


# Admins see only their organization's AI logs; employees are refused; the superadmin sees all.
def test_agent_activity_logs_are_scoped_and_role_protected(client, admin_headers, super_headers, db):
    own = db.scalar(select(models.User).where(models.User.username == "ceo.nx"))
    other = db.scalar(select(models.User).where(models.User.username == "ceo.gv"))
    db.add_all([
        models.AgentLog(user_id=own.id, role=own.role, agent="org", organization_id=own.organization_id,
                        tool="org_summary", arguments="{}", row_count=1),
        models.AgentLog(user_id=other.id, role=other.role, agent="org", organization_id=other.organization_id,
                        tool="org_summary", arguments="{}", row_count=1),
    ])
    db.commit()

    response = client.get("/agent/logs?limit=10", headers=admin_headers["ceo.nx"])
    assert response.status_code == 200, response.text
    assert response.json()
    assert {row["organization_id"] for row in response.json()} == {own.organization_id}
    global_response = client.get("/agent/logs?limit=500", headers=super_headers)
    assert global_response.status_code == 200, global_response.text
    assert {own.organization_id, other.organization_id} <= {
        row["organization_id"] for row in global_response.json()
    }

    employee_login = client.post("/auth/login", data={"username": "bilal.ahmed", "password": "employee123"})
    employee_headers = {"Authorization": f"Bearer {employee_login.json()['access_token']}"}
    assert client.get("/agent/logs", headers=employee_headers).status_code == 403
